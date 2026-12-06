"""Соревнования: создание, список, жизненный цикл, судьи, приглашения.

Все значимые действия пишутся в аудит-лог и порождают уведомления по ТЗ."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import lock_for_write
from ..deps import get_current_user, get_db
from ..idempotency import Action
from ..models import (
    Competition,
    CompetitionStatus,
    Invite,
    Judge,
    Participant,
    Score,
    User,
    utcnow,
)
from ..schemas import (
    CompetitionDetailOut,
    CompetitionIn,
    CompetitionOut,
    ConfirmEmailIn,
    CriteriaUpdateIn,
    CriterionOut,
    DatePeriod,
    FinishOut,
    InviteIn,
    InviteOut,
    JudgeBrief,
)
from ..scoring import competition_criteria
from ..security import random_token
from ..services import (
    audit,
    comp_judge_users,
    fio_display,
    get_competition,
    is_judge,
    notify_all_judges,
    notify_user,
    require_admin,
    require_member,
    require_status,
    send_email,
)
from ..settings import settings

router = APIRouter(prefix="/competitions", tags=["Соревнования"])


def _date_periods(data: CompetitionIn) -> list[DatePeriod]:
    if data.date_periods is not None:
        return data.date_periods
    periods = []
    try:
        for segment in (data.dates or "").split(","):
            dates = re.split(r"\s*[-–—]\s*", segment.strip())
            if len(dates) not in (1, 2) or not all(
                re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", date) for date in dates
            ):
                raise ValueError
            values = [datetime.strptime(date, "%d.%m.%Y").date() for date in dates]
            periods.append(
                DatePeriod(start=values[0], end=values[1] if len(values) == 2 else None)
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Некорректные даты соревнования") from exc
    return periods


def _brief(comp: Competition, user_id: int) -> CompetitionOut:
    return CompetitionOut(
        id=comp.id,
        name=comp.name,
        place=comp.place,
        dates=comp.dates,
        status=comp.status,
        is_admin=comp.admin_id == user_id,
        admin_id=comp.admin_id,
        date_periods=comp.date_periods,
        criteria=competition_criteria(comp),
    )


@router.post("", response_model=CompetitionOut, status_code=201, summary="Создать соревнование")
def create_competition(
    data: CompetitionIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    action = Action(db, request, user.id, data.model_dump(mode="json"))
    if (previous := action.previous()) is not None:
        return previous
    periods = _date_periods(data)
    dates = ", ".join(
        period.start.strftime("%d.%m.%Y")
        + (" — " + period.end.strftime("%d.%m.%Y") if period.end is not None else "")
        for period in periods
    )
    comp = Competition(
        name=data.name.strip(),
        place=data.place.strip(),
        dates=dates,
        date_periods=[period.model_dump(mode="json") for period in periods],
        criteria=[{"id": "score", "name": "Балл"}],
        admin_id=user.id,
    )
    db.add(comp)
    db.flush()
    # Создатель автоматически становится судьёй соревнования (ТЗ)
    db.add(Judge(competition_id=comp.id, user_id=user.id))
    audit(
        db,
        request,
        user,
        "admin",
        "create",
        "competition",
        comp.id,
        new_value={"name": comp.name, "dates": comp.dates, "place": comp.place},
    )
    result = action.store(_brief(comp, user.id).model_dump(mode="json"))
    db.commit()
    return result


@router.put("/{competition_id}/criteria", response_model=list[CriterionOut])
def update_criteria(
    competition_id: int,
    data: CriteriaUpdateIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    require_status(comp, CompetitionStatus.planned)
    previous = competition_criteria(comp)
    known = {criterion["id"] for criterion in previous}
    names = {criterion.name.casefold() for criterion in data.criteria}
    ids = [criterion.id for criterion in data.criteria if criterion.id is not None]
    if len(names) != len(data.criteria):
        raise HTTPException(status_code=422, detail="Названия критериев должны быть уникальными")
    if len(set(ids)) != len(ids) or not set(ids) <= known:
        raise HTTPException(status_code=422, detail="Некорректный идентификатор критерия")
    criteria = [
        {"id": criterion.id or uuid4().hex, "name": criterion.name} for criterion in data.criteria
    ]
    if criteria != previous:
        comp.criteria = criteria
        audit(
            db,
            request,
            user,
            "admin",
            "update",
            "criteria",
            comp.id,
            old_value={"criteria": previous},
            new_value={"criteria": criteria},
        )
    db.commit()
    return criteria


@router.get("", response_model=list[CompetitionOut], summary="Список моих соревнований")
def list_competitions(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comps = db.execute(
        select(Competition)
        .join(Judge, Judge.competition_id == Competition.id)
        .where(Judge.user_id == user.id, Competition.deleted.is_(False))
        .order_by(Competition.id.desc())
    ).scalars()
    return [_brief(c, user.id) for c in comps]


@router.get(
    "/{competition_id}",
    response_model=CompetitionDetailOut,
    summary="Информация о соревновании и список судей",
)
def competition_detail(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    judges = [
        JudgeBrief(id=j.id, full_name=j.full_name, email=j.email)
        for j in comp_judge_users(db, comp.id)
    ]
    return CompetitionDetailOut(**_brief(comp, user.id).model_dump(), judges=judges)


@router.delete("/{competition_id}", status_code=204, summary="Удалить соревнование (soft-delete)")
def delete_competition(
    competition_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    action = Action(db, request, user.id)
    if action.previous() is not None:
        return
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    # Удаление разрешено до начала и после завершения; во время — запрещено (ТЗ)
    require_status(comp, CompetitionStatus.planned, CompetitionStatus.finished)

    # При ручном удалении все судьи получают уведомление (ТЗ)
    notify_all_judges(db, comp, "deleted", f"Соревнование «{comp.name}» удалено администратором")
    comp.deleted = True
    comp.deleted_at = utcnow()
    # Аннулируем необработанные приглашения
    for invite in db.execute(
        select(Invite).where(Invite.competition_id == comp.id, Invite.status == "pending")
    ).scalars():
        invite.status = "expired"
    audit(
        db,
        request,
        user,
        "admin",
        "delete",
        "competition",
        comp.id,
        old_value={"name": comp.name, "status": comp.status},
    )
    action.store({})
    db.commit()


@router.post(
    "/{competition_id}/start",
    response_model=CompetitionOut,
    summary="Начать соревнование",
)
def start_competition(
    competition_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    action = Action(db, request, user.id)
    if (previous := action.previous()) is not None:
        return previous
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    if comp.status != CompetitionStatus.planned.value:
        raise HTTPException(status_code=409, detail="Соревнование уже начато или завершено")
    if not competition_criteria(comp):
        raise HTTPException(status_code=409, detail="Добавьте хотя бы один критерий")
    if (
        db.scalar(select(Participant.id).where(Participant.competition_id == comp.id).limit(1))
        is None
    ):
        raise HTTPException(status_code=409, detail="Добавьте хотя бы одного участника")
    comp.status = CompetitionStatus.started.value
    # После старта все необработанные приглашения истекают (ТЗ)
    for invite in db.execute(
        select(Invite).where(Invite.competition_id == comp.id, Invite.status == "pending")
    ).scalars():
        invite.status = "expired"
    notify_all_judges(db, comp, "started", f"Соревнование «{comp.name}» началось")
    audit(
        db,
        request,
        user,
        "admin",
        "start",
        "competition",
        comp.id,
        old_value={"status": "planned"},
        new_value={"status": "started"},
    )
    result = action.store(_brief(comp, user.id).model_dump(mode="json"))
    db.commit()
    return result


def _finish_details(db: Session, comp: Competition) -> FinishOut:
    participants = list(
        db.execute(
            select(Participant)
            .where(Participant.competition_id == comp.id)
            .order_by(Participant.id)
        ).scalars()
    )
    scored_ids = {
        pid
        for (pid,) in db.execute(
            select(Score.participant_id).where(Score.competition_id == comp.id)
        )
    }
    unmarked = [fio_display(p) for p in participants if p.id not in scored_ids]
    # Предупреждение (не блокирующее): судьи, не оценившие части участников
    warnings: list[str] = []
    for judge in comp_judge_users(db, comp.id):
        judged = {
            pid
            for (pid,) in db.execute(
                select(Score.participant_id).where(
                    Score.competition_id == comp.id, Score.judge_id == judge.id
                )
            )
        }
        missed = [fio_display(p) for p in participants if p.id not in judged]
        if missed:
            warnings.append(f"Судья {judge.full_name} не оценил участников: {', '.join(missed)}")
    return FinishOut(status=comp.status, unmarked_participants=unmarked, warnings=warnings)


@router.get("/{competition_id}/finish-preview", response_model=FinishOut)
def finish_preview(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    require_status(comp, CompetitionStatus.started)
    return _finish_details(db, comp)


@router.post(
    "/{competition_id}/finish", response_model=FinishOut, summary="Завершить соревнование"
)
def finish_competition(
    competition_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    action = Action(db, request, user.id)
    if (previous := action.previous()) is not None:
        return previous
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    require_status(comp, CompetitionStatus.started)
    details = _finish_details(db, comp)
    if details.unmarked_participants:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Завершение невозможно: есть участники без оценок",
                "participants": details.unmarked_participants,
            },
        )

    comp.status = CompetitionStatus.finished.value
    comp.finished_at = utcnow()
    notify_all_judges(db, comp, "finished", f"Соревнование «{comp.name}» завершено")
    audit(
        db,
        request,
        user,
        "admin",
        "finish",
        "competition",
        comp.id,
        old_value={"status": "started"},
        new_value={"status": "finished"},
    )
    result = action.store(
        FinishOut(
            status=comp.status, unmarked_participants=[], warnings=details.warnings
        ).model_dump()
    )
    db.commit()
    return result


@router.get("/{competition_id}/judges", response_model=list[JudgeBrief], summary="Список судей")
def list_judges(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    return [
        JudgeBrief(id=j.id, full_name=j.full_name, email=j.email)
        for j in comp_judge_users(db, comp.id)
    ]


@router.delete(
    "/{competition_id}/judges/{user_id}",
    status_code=204,
    summary="Удалить судью из соревнования (только до начала)",
)
def remove_judge(
    competition_id: int,
    user_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    require_status(comp, CompetitionStatus.planned)
    if user_id == comp.admin_id:
        raise HTTPException(
            status_code=403,
            detail="Удаление администратора соревнования запрещено",
        )
    link = db.execute(
        select(Judge).where(Judge.competition_id == comp.id, Judge.user_id == user_id)
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(
            status_code=404,
            detail="Этот пользователь не является судьёй соревнования",
        )

    removed = db.get(User, user_id)
    db.delete(link)
    if removed is not None:
        # Удалённый судья получает уведомление (ТЗ)
        notify_user(db, removed, "removed", f"Вы удалены из соревнования «{comp.name}»")
    audit(
        db,
        request,
        user,
        "admin",
        "delete",
        "judge_link",
        f"{comp.id}/{user_id}",
        old_value={"user_id": user_id},
    )
    db.commit()


# ---------------------------------------------------------------------------
# Приглашения
# ---------------------------------------------------------------------------


@router.post(
    "/{competition_id}/invites",
    response_model=InviteOut,
    status_code=201,
    summary="Пригласить судью по email (только до начала)",
)
def create_invite(
    competition_id: int,
    data: InviteIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    action = Action(db, request, user.id, data.model_dump())
    if (previous := action.previous()) is not None:
        return previous
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    # Отправка приглашений разрешена только до начала соревнования (ТЗ)
    require_status(comp, CompetitionStatus.planned)

    # Судья уже состоит в соревновании — приглашение не нужно
    invitee = db.execute(select(User).where(User.email == data.email)).scalar_one_or_none()
    if invitee is not None and is_judge(db, comp.id, invitee.id):
        raise HTTPException(
            status_code=409,
            detail="Этот пользователь уже является судьёй соревнования",
        )

    # Одновременно может висеть только одно неотвеченное приглашение
    pending = db.execute(
        select(Invite).where(
            Invite.competition_id == comp.id,
            Invite.email == data.email,
            Invite.status == "pending",
        )
    ).scalar_one_or_none()
    if pending is not None and pending.expires_at <= utcnow():
        pending.status = "expired"
        pending = None
    if pending is not None:
        raise HTTPException(
            status_code=409,
            detail="Приглашение этому судье уже отправлено и ещё не обработано "
            "(дождитесь ответа или истечения срока)",
        )

    link, decline_link = random_token(), random_token()
    invite = Invite(
        competition_id=comp.id,
        email=data.email,
        expires_at=utcnow() + timedelta(days=settings.INVITE_TTL_DAYS),
        link_token=_link_digest(link),
        decline_token=_link_digest(decline_link),
    )
    db.add(invite)
    db.flush()
    site = settings.APP_PUBLIC_URL + "/#"
    letter = (
        f"Судья {user.full_name} ({user.email}) приглашает вас в соревнование "
        f"«{comp.name}» (№{comp.id}). Даты: {comp.dates}. Место: {comp.place}.\n"
        f"Открыть приглашение: {site}{urlencode({'invitation': link})}\n"
        f"Отказаться: {site}{urlencode({'decline_invitation': decline_link})}"
    )
    send_email(db, data.email, "Приглашение в соревнование", letter)
    # Уведомление о приглашении, если аккаунт уже существует (ТЗ)
    if invitee is not None:
        notify_user(
            db,
            invitee,
            "invited",
            f"Вас пригласили в соревнование «{comp.name}» ({comp.dates})",
            email_copy=False,
        )
    audit(
        db,
        request,
        user,
        "admin",
        "invite",
        "invite",
        invite.id,
        new_value={"email": data.email, "competition_id": comp.id},
    )
    result = action.store(InviteOut.model_validate(invite).model_dump(mode="json"))
    db.commit()
    return result


@router.get(
    "/{competition_id}/invites",
    response_model=list[InviteOut],
    summary="Список приглашений (для администратора)",
)
def list_invites(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    invites = db.execute(
        select(Invite)
        .where(
            Invite.competition_id == comp.id,
            Invite.status == "pending",
            Invite.expires_at > utcnow(),
        )
        .order_by(Invite.id)
    ).scalars()
    return [InviteOut.model_validate(i) for i in invites]


def _get_invite(db: Session, competition_id: int, invite_id: int) -> Invite:
    invite = db.get(Invite, invite_id)
    if invite is None or invite.competition_id != competition_id:
        raise HTTPException(status_code=404, detail="Приглашение не найдено")
    return invite


def _check_invite_usable(invite: Invite, comp: Competition) -> None:
    if invite.status in ("expired", "revoked") or comp.deleted:
        # Истёкшее (в т.ч. аннулированное стартом соревнования) принимать нельзя (ТЗ)
        raise HTTPException(
            status_code=410,
            detail="Срок действия приглашения истёк или соревнование уже началось",
        )
    if invite.status != "pending":
        raise HTTPException(status_code=409, detail="Приглашение уже обработано")
    if invite.expires_at <= utcnow():
        raise HTTPException(status_code=410, detail="Срок действия приглашения истёк")
    if comp.status != CompetitionStatus.planned.value:
        # После начала соревнования приглашения недоступны (ТЗ)
        raise HTTPException(
            status_code=410,
            detail="Соревнование уже началось — приглашение истекло",
        )


@router.post(
    "/{competition_id}/invites/{invite_id}/accept",
    response_model=InviteOut,
    summary="Принять приглашение",
)
def accept_invite(
    competition_id: int,
    invite_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = get_competition(db, competition_id)
    invite = _get_invite(db, competition_id, invite_id)
    if invite.email != user.email:
        raise HTTPException(
            status_code=403,
            detail="Приглашение предназначено другому пользователю",
        )
    _check_invite_usable(invite, comp)

    invite.status = "accepted"
    already = db.execute(
        select(Judge).where(Judge.competition_id == comp.id, Judge.user_id == user.id)
    ).scalar_one_or_none()
    if already is None:
        db.add(Judge(competition_id=comp.id, user_id=user.id))
    # Администратор получает уведомление об изменении статуса приглашения (ТЗ)
    admin = db.get(User, comp.admin_id)
    if admin is not None:
        notify_user(
            db,
            admin,
            "invite_status",
            f"Судья {user.full_name} принял приглашение в «{comp.name}»",
        )
    audit(
        db,
        request,
        user,
        "judge",
        "accept",
        "invite",
        invite.id,
        new_value={"competition_id": comp.id},
    )
    db.commit()
    db.refresh(invite)
    return InviteOut.model_validate(invite)


@router.post(
    "/{competition_id}/invites/{invite_id}/decline",
    response_model=InviteOut,
    summary="Отклонить приглашение",
)
def decline_invite(
    competition_id: int,
    invite_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = get_competition(db, competition_id)
    invite = _get_invite(db, competition_id, invite_id)
    if invite.email != user.email:
        raise HTTPException(
            status_code=403,
            detail="Приглашение предназначено другому пользователю",
        )
    _check_invite_usable(invite, comp)

    invite.status = "declined"
    admin = db.get(User, comp.admin_id)
    if admin is not None:
        notify_user(
            db,
            admin,
            "invite_status",
            f"Судья {user.full_name} отклонил приглашение в «{comp.name}»",
        )
    audit(
        db,
        request,
        user,
        "judge",
        "decline",
        "invite",
        invite.id,
        new_value={"competition_id": comp.id},
    )
    db.commit()
    db.refresh(invite)
    return InviteOut.model_validate(invite)


def _link_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("/invitation-links/check", summary="Проверить ссылку приглашения")
def invitation_link(data: ConfirmEmailIn, decline: bool = False, db: Session = Depends(get_db)):
    field = Invite.decline_token if decline else Invite.link_token
    invite = db.scalar(select(Invite).where(field == _link_digest(data.token)))
    if invite is None:
        raise HTTPException(status_code=404, detail="Приглашение не найдено")
    comp = db.get(Competition, invite.competition_id)
    if comp is None:
        raise HTTPException(status_code=404, detail="Приглашение не найдено")
    _check_invite_usable(invite, comp)
    registered = db.scalar(select(User.id).where(User.email == invite.email)) is not None
    return {"email": invite.email, "registered": registered}


@router.post("/invitation-links/decline", status_code=204)
def decline_by_link(data: ConfirmEmailIn, request: Request, db: Session = Depends(get_db)):
    lock_for_write(db)
    invite = db.scalar(select(Invite).where(Invite.decline_token == _link_digest(data.token)))
    if invite is None:
        raise HTTPException(status_code=404, detail="Приглашение не найдено")
    comp = db.get(Competition, invite.competition_id)
    if comp is None:
        raise HTTPException(status_code=404, detail="Приглашение не найдено")
    _check_invite_usable(invite, comp)
    invite.status = "declined"
    admin = db.get(User, comp.admin_id)
    if admin is not None:
        notify_user(db, admin, "invite_status", f"Приглашение в «{comp.name}» отклонено адресатом")
    audit(db, request, None, "guest", "decline", "invite", invite.id)
    db.commit()


@router.delete("/{competition_id}/invites/{invite_id}", status_code=204)
def revoke_invite(
    competition_id: int,
    invite_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    invite = _get_invite(db, competition_id, invite_id)
    if invite.status == "revoked":
        return
    _check_invite_usable(invite, comp)
    invite.status = "revoked"
    audit(db, request, user, "admin", "revoke", "invite", invite.id)
    db.commit()


@router.get("/{competition_id}/judge-search", response_model=list[JudgeBrief])
def judge_search(
    competition_id: int,
    q: str = Query(min_length=2, max_length=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    require_admin(comp, user)
    require_status(comp, CompetitionStatus.planned)
    term = " ".join(q.casefold().split())
    candidates = db.scalars(
        select(User)
        .where(
            User.email_confirmed.is_(True),
            User.id.not_in(select(Judge.user_id).where(Judge.competition_id == comp.id)),
        )
        .order_by(User.full_name)
    )
    matches = []
    for candidate in candidates:
        if term and term in " ".join(candidate.full_name.casefold().split()):
            matches.append(
                JudgeBrief(
                    id=candidate.id,
                    full_name=candidate.full_name,
                    email=candidate.email,
                )
            )
            if len(matches) == 20:
                break
    return matches
