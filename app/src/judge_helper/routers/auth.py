"""Авторизация: регистрация с подтверждением email, JWT-вход, refresh/logout,
восстановление пароля (24 ч, завершает все сессии),
ограничение неудачных попыток входа (5 за 15 минут)."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import lock_for_write
from ..deps import get_current_user, get_db
from ..middleware import LoginThrottler
from ..models import AuthToken, RevokedToken, User, utcnow
from ..schemas import (
    ChangePasswordIn,
    ConfirmEmailIn,
    ForgotPasswordIn,
    ForgotPasswordOut,
    LoginIn,
    LoginOut,
    LogoutIn,
    ProfileUpdateIn,
    RefreshIn,
    RefreshOut,
    RegisterIn,
    RegisterOut,
    ResendConfirmationIn,
    ResetPasswordIn,
    UserOut,
)
from ..security import (
    PASSWORD_PREFIX,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    random_token,
    verify_password,
)
from ..services import anonymize_user, audit, send_email
from ..settings import settings

router = APIRouter(prefix="/auth", tags=["Авторизация"])


def _issue_tokens(user: User) -> dict:
    return {
        "access_token": create_access_token(
            user.id, user.token_version, settings.SECRET_KEY, settings.ACCESS_TOKEN_TTL_MIN
        ),
        "refresh_token": create_refresh_token(
            user.id, user.token_version, settings.SECRET_KEY, settings.REFRESH_TOKEN_TTL_DAYS
        ),
    }


def _get_user_by_email(db: Session, email: str) -> User | None:
    return db.execute(select(User).where(User.email == email.strip().lower())).scalar_one_or_none()


def _confirmation_lifetime(user: User) -> bool:
    return utcnow() < user.created_at + timedelta(days=3)


def _send_confirmation(db: Session, user: User) -> str:
    token = random_token()
    user.confirmation_attempts += 1
    db.add(
        AuthToken(
            user_id=user.id,
            type="confirm",
            token=token,
            expires_at=min(utcnow() + timedelta(hours=24), user.created_at + timedelta(days=3)),
        )
    )
    link = settings.APP_PUBLIC_URL + "/#" + urlencode({"confirm": token})
    send_email(db, user.email, "Подтверждение электронной почты", f"Подтвердите адрес: {link}")
    return token


# ------------------------------ Регистрация --------------------------------


@router.post(
    "/register",
    response_model=RegisterOut,
    status_code=201,
    summary="Регистрация судьи (с подтверждением email)",
)
def register(data: RegisterIn, request: Request, db: Session = Depends(get_db)):
    lock_for_write(db)
    if _get_user_by_email(db, data.email) is not None:
        raise HTTPException(
            status_code=409,
            detail="Пользователь с таким email уже зарегистрирован",
        )

    user = User(
        email=data.email,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        email_confirmed=False,
    )
    db.add(user)
    db.flush()

    token = _send_confirmation(db, user)
    audit(db, request, user, "judge", "create", "user", user.id, new_value={"email": user.email})
    db.commit()
    db.refresh(user)

    return RegisterOut(
        user=UserOut.model_validate(user),
        # Только в демо-режиме: иначе токен доступен лишь из письма
        confirmation_token=token if settings.ECHO_EMAIL_TOKENS else None,
    )


@router.post("/confirm-email", summary="Подтверждение email по токену из письма")
def confirm_email(data: ConfirmEmailIn, db: Session = Depends(get_db)):
    lock_for_write(db)
    auth_token = db.execute(
        select(AuthToken).where(AuthToken.token == data.token, AuthToken.type == "confirm")
    ).scalar_one_or_none()
    if auth_token is None or auth_token.used:
        raise HTTPException(status_code=400, detail="Неверный токен подтверждения")
    if auth_token.expires_at <= utcnow():
        raise HTTPException(status_code=410, detail="Срок действия ссылки истёк")

    user = db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(status_code=400, detail="Пользователь не найден")
    if not _confirmation_lifetime(user):
        raise HTTPException(status_code=410, detail="Срок подтверждения учётной записи истёк")
    user.email_confirmed = True
    auth_token.used = True
    db.commit()
    return {"status": "confirmed"}


@router.post("/resend-confirmation", response_model=RegisterOut, summary="Отправить новую ссылку")
def resend_confirmation(data: ResendConfirmationIn, db: Session = Depends(get_db)):
    lock_for_write(db)
    user = _get_user_by_email(db, data.email)
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Неверный email или пароль")
    if user.email_confirmed:
        raise HTTPException(status_code=409, detail="Адрес уже подтверждён")
    if not _confirmation_lifetime(user) or user.confirmation_attempts >= 3:
        raise HTTPException(status_code=410, detail="Возможности подтверждения исчерпаны")
    if db.scalar(
        select(AuthToken.id)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.type == "confirm",
            AuthToken.used.is_(False),
            AuthToken.expires_at > utcnow(),
        )
        .limit(1)
    ):
        raise HTTPException(status_code=409, detail="Действующая ссылка уже отправлена")
    token = _send_confirmation(db, user)
    db.commit()
    return RegisterOut(
        user=UserOut.model_validate(user),
        confirmation_token=token if settings.ECHO_EMAIL_TOKENS else None,
        message="Отправлена новая ссылка для подтверждения адреса.",
    )


# ---------------------------------- Вход -----------------------------------


@router.post("/login", response_model=LoginOut, summary="Вход (после подтверждения email)")
def login(data: LoginIn, request: Request, db: Session = Depends(get_db)):
    throttler: LoginThrottler = request.app.state.login_throttler
    ip = request.client.host if request.client else "unknown"
    key = f"{data.email.strip().lower()}|{ip}"

    # Не более 5 неудачных попыток за 15 минут (ТЗ)
    if throttler.blocked(key):
        raise HTTPException(
            status_code=429,
            detail="Слишком много неудачных попыток входа. Повторите через 15 минут",
        )

    user = _get_user_by_email(db, data.email)
    if user is None or not verify_password(data.password, user.password_hash):
        throttler.register_failure(key)
        raise HTTPException(status_code=401, detail="Неверный email или пароль")

    if not user.email_confirmed:
        raise HTTPException(
            status_code=403,
            detail="Email не подтверждён — проверьте письмо и подтвердите регистрацию",
        )

    if not user.password_hash.startswith(PASSWORD_PREFIX):
        previous_hash = user.password_hash
        password_hash = hash_password(data.password)
        lock_for_write(db)
        if user.password_hash != previous_hash:
            raise HTTPException(status_code=401, detail="Неверный email или пароль")
        user.password_hash = password_hash
    user.last_active_at = utcnow()
    db.commit()
    return LoginOut(user=UserOut.model_validate(user), **_issue_tokens(user))


# ------------------------------ Refresh / logout ----------------------------


@router.post("/refresh", response_model=RefreshOut, summary="Обновление access-токена")
def refresh(data: RefreshIn, request: Request, db: Session = Depends(get_db)):
    lock_for_write(db)
    try:
        payload = decode_token(data.refresh_token, settings.SECRET_KEY, expected_type="refresh")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Неверный или просроченный refresh-токен")

    if db.query(RevokedToken).filter(RevokedToken.jti == payload.get("jti", "")).first():
        raise HTTPException(status_code=401, detail="Refresh-токен отозван")

    user = db.get(User, int(payload["sub"]))
    if user is None or user.token_version != payload.get("ver", -1):
        raise HTTPException(status_code=401, detail="Сессия завершена — войдите заново")

    # Ротация refresh-токена (защита от кражи): предъявленный токен отзывается
    # до выдачи новой пары, поэтому повторное его использование обнаруживается
    # проверкой выше и завершается 401.
    db.add(
        RevokedToken(
            jti=payload["jti"],
            expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
        )
    )
    db.commit()
    return RefreshOut(**_issue_tokens(user))


@router.post("/logout", status_code=204, summary="Выход (отзыв токенов)")
def logout(
    data: LogoutIn, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    auth_header = request.headers.get("authorization", "")
    access = auth_header[len("Bearer ") :].strip() if auth_header.startswith("Bearer ") else ""
    try:
        payload = decode_token(access, settings.SECRET_KEY, expected_type="access")
        db.add(
            RevokedToken(
                jti=payload["jti"],
                expires_at=utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_TTL_MIN),
            )
        )
    except jwt.PyJWTError:
        pass
    if data.refresh_token:
        try:
            rp = decode_token(data.refresh_token, settings.SECRET_KEY, expected_type="refresh")
            if int(rp["sub"]) == user.id and not db.scalar(
                select(RevokedToken.id).where(RevokedToken.jti == rp["jti"])
            ):
                db.add(
                    RevokedToken(
                        jti=rp["jti"],
                        expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
                    )
                )
        except jwt.PyJWTError:
            pass
    db.commit()


# --------------------------- Восстановление пароля -------------------------


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordOut,
    summary="Запрос ссылки сброса пароля (срок 24 часа)",
)
def forgot_password(data: ForgotPasswordIn, request: Request, db: Session = Depends(get_db)):
    user = _get_user_by_email(db, data.email)
    # Не раскрываем существование аккаунта — одинаковый ответ в любом случае
    reset_token = None
    if user is not None:
        reset_token = random_token()
        db.add(
            AuthToken(
                user_id=user.id,
                type="reset",
                token=reset_token,
                expires_at=utcnow() + timedelta(hours=settings.RESET_TTL_HOURS),
            )
        )
        send_email(
            db,
            user.email,
            "Сброс пароля",
            f"Ссылка действует 24 часа: {settings.APP_PUBLIC_URL}/#"
            + urlencode({"reset": reset_token}),
        )
        audit(
            db,
            request,
            user,
            "judge",
            "update",
            "user",
            user.id,
            new_value={"action": "password_reset_requested"},
        )
        db.commit()
    return ForgotPasswordOut(
        reset_token=reset_token if settings.ECHO_EMAIL_TOKENS else None,
    )


@router.post("/reset-password", summary="Сброс пароля по токену (завершает все сессии)")
def reset_password(data: ResetPasswordIn, request: Request, db: Session = Depends(get_db)):
    lock_for_write(db)
    auth_token = db.execute(
        select(AuthToken).where(AuthToken.token == data.token, AuthToken.type == "reset")
    ).scalar_one_or_none()
    if auth_token is None or auth_token.used:
        raise HTTPException(status_code=400, detail="Неверный токен сброса")
    if auth_token.expires_at <= utcnow():
        raise HTTPException(status_code=410, detail="Срок действия ссылки истёк")

    user = db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(status_code=400, detail="Пользователь не найден")

    user.password_hash = hash_password(data.new_password)
    # Все активные сессии завершаются (ТЗ)
    user.token_version += 1
    auth_token.used = True
    db.query(AuthToken).filter(
        AuthToken.user_id == user.id, AuthToken.type == "reset", AuthToken.id != auth_token.id
    ).update({AuthToken.used: True}, synchronize_session=False)
    audit(
        db,
        request,
        user,
        "judge",
        "update",
        "user",
        user.id,
        new_value={"action": "password_reset"},
    )
    db.commit()
    return {"status": "password_changed", "sessions_terminated": True}


# ---------------------------------- Профиль ---------------------------------


@router.get("/me", response_model=UserOut, summary="Текущий пользователь")
def me(user=Depends(get_current_user)):
    return UserOut.model_validate(user)


@router.patch("/me", response_model=UserOut, summary="Изменить имя в профиле")
def update_profile(
    data: ProfileUpdateIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    previous = user.full_name
    user.full_name = data.full_name
    if previous != data.full_name:
        audit(
            db,
            request,
            user,
            "judge",
            "update",
            "user",
            user.id,
            old_value={"full_name": previous},
            new_value={"full_name": user.full_name},
        )
    db.commit()
    return UserOut.model_validate(user)


@router.delete("/me", status_code=204, summary="Удалить персональные данные профиля")
def delete_profile(
    data: ResendConfirmationIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    if data.email.strip().lower() != user.email or not verify_password(
        data.password, user.password_hash
    ):
        raise HTTPException(status_code=422, detail="Проверьте адрес и пароль")
    anonymize_user(db, user)
    db.commit()


@router.post("/change-password", response_model=LoginOut, summary="Сменить пароль из профиля")
def change_password(
    data: ChangePasswordIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=422, detail="Текущий пароль неверен")
    user.password_hash = hash_password(data.new_password)
    user.token_version += 1
    db.query(AuthToken).filter(AuthToken.user_id == user.id, AuthToken.type == "reset").update(
        {AuthToken.used: True}, synchronize_session=False
    )
    audit(
        db,
        request,
        user,
        "judge",
        "update",
        "user",
        user.id,
        new_value={"action": "password_changed"},
    )
    db.commit()
    return LoginOut(user=UserOut.model_validate(user), **_issue_tokens(user))
