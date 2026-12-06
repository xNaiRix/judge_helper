"""Pydantic-схемы (входные и выходные DTO)."""

from __future__ import annotations

from datetime import date, datetime
from email.errors import HeaderParseError
from email.headerregistry import Address
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import Category


def normalized_email(value: str) -> str:
    raw = value.strip().lower()
    if len(raw) > 254 or any(ch.isspace() for ch in raw):
        raise ValueError("Некорректный адрес электронной почты")
    try:
        address = Address(addr_spec=raw)
        if not address.username or "." not in address.domain or address.addr_spec != raw:
            raise ValueError
    except (ValueError, HeaderParseError) as exc:
        raise ValueError("Некорректный адрес электронной почты") from exc
    return raw


class RegisterIn(BaseModel):
    email: str = Field(max_length=255)
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    adult: bool  # обязательное подтверждение 18+

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return normalized_email(v)

    @field_validator("full_name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("adult")
    @classmethod
    def check_adult(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Подтверждение совершеннолетия (18+) обязательно")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    email_confirmed: bool = False
    notifications_enabled: bool = True
    email_notifications_enabled: bool = False


class RegisterOut(BaseModel):
    """Ответ регистрации: access/refresh НЕ выдаются до подтверждения email."""

    user: UserOut
    # Токен подтверждения возвращается только в демо-режиме (ECHO_EMAIL_TOKENS);
    # в production письмо уходит на email пользователя.
    confirmation_token: str | None = None
    message: str = "Зарегистрировано. Подтвердите email, чтобы войти."


class LoginOut(BaseModel):
    access_token: str
    refresh_token: str
    user: UserOut


class RefreshIn(BaseModel):
    refresh_token: str


class RefreshOut(BaseModel):
    access_token: str
    refresh_token: str


class LogoutIn(BaseModel):
    refresh_token: str | None = None


class ConfirmEmailIn(BaseModel):
    token: str


class ResendConfirmationIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=128)


class ProfileUpdateIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=255)

    @field_validator("full_name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class ForgotPasswordIn(BaseModel):
    email: str


class ForgotPasswordOut(BaseModel):
    message: str = "Если аккаунт существует, письмо со ссылкой для сброса отправлено"
    reset_token: str | None = None  # только в демо-режиме


class ResetPasswordIn(BaseModel):
    token: str
    new_password: str = Field(min_length=6, max_length=128)


# --------------------------- Соревнования ----------------------------------


class DatePeriod(BaseModel):
    start: date
    end: date | None = None

    @model_validator(mode="after")
    def validate_order(self):
        if self.end is not None and self.end < self.start:
            raise ValueError("Конец периода не может быть раньше начала")
        return self


class CriterionIn(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=50)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class CriteriaUpdateIn(BaseModel):
    criteria: list[CriterionIn] = Field(max_length=10)


class CriterionOut(BaseModel):
    id: str
    name: str


class CompetitionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    place: str = Field(min_length=1, max_length=200)
    dates: str | None = Field(default=None, min_length=1, max_length=200)
    date_periods: list[DatePeriod] | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("name", "place", "dates", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_dates(self):
        if (self.dates is None) == (self.date_periods is None):
            raise ValueError("Укажите даты соревнования")
        return self


class JudgeBrief(BaseModel):
    id: int
    full_name: str
    email: str


class CompetitionOut(BaseModel):
    id: int
    name: str
    place: str
    dates: str
    status: str
    is_admin: bool
    admin_id: int | None = None
    date_periods: list[DatePeriod] | None = None
    criteria: list[CriterionOut] = Field(default_factory=list)


class CompetitionDetailOut(CompetitionOut):
    judges: list[JudgeBrief]


class InviteIn(BaseModel):
    email: str = Field(max_length=255)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return normalized_email(v)


class InviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    status: str
    created_at: datetime
    expires_at: datetime


class ParticipantIn(BaseModel):
    last_name: str = Field(min_length=1, max_length=100)
    first_name: str = Field(min_length=1, max_length=100)
    patronymic: str = Field(default="", max_length=100)
    category: Category
    comment: str = Field(default="", max_length=1000)


class ParticipantUpdateIn(BaseModel):
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    patronymic: str | None = Field(default=None, max_length=100)
    category: Category | None = None
    comment: str | None = Field(default=None, max_length=1000)


class ParticipantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    last_name: str
    first_name: str
    patronymic: str
    category: str
    comment: str


Point = Annotated[int, Field(strict=True, ge=0, le=10)]


class CriterionScoreIn(BaseModel):
    criterion_id: str
    value: Point


class ScoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: list[CriterionScoreIn] | None = Field(default=None, max_length=10)
    artistry: Point | None = None
    technique: Point | None = None
    comment: str = Field(default="", max_length=2000)


class ScoreOut(BaseModel):
    participant_id: int
    artistry: int | None = None
    technique: int | None = None
    values: dict[str, int] = Field(default_factory=dict)
    total: int
    comment: str


class MyScoreOut(BaseModel):
    """Своя оценка с карточкой участника (список «мои оценки»)."""

    participant: ParticipantOut
    artistry: int | None = None
    technique: int | None = None
    values: dict[str, int] = Field(default_factory=dict)
    total: int
    comment: str


class JudgeScoreOut(BaseModel):
    judge: str
    email: str
    artistry: int | None = None
    technique: int | None = None
    values: dict[str, int] = Field(default_factory=dict)
    total: int
    comment: str


class ResultRow(BaseModel):
    participant: ParticipantOut
    competition_score: float | None  # соревновательный балл
    criteria_scores: dict[str, float | None] = Field(default_factory=dict)
    artistry_score: float | None  # итоговая артистичность
    technique_score: float | None  # итоговая техника
    judges: list[JudgeScoreOut] | None = None  # только для администратора


class FinishOut(BaseModel):
    status: str
    unmarked_participants: list[str]
    warnings: list[str]


# ------------------------- Уведомления и настройки -------------------------


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    notifications_enabled: bool
    email_notifications_enabled: bool


class SettingsUpdateIn(BaseModel):
    notifications_enabled: bool | None = None
    email_notifications_enabled: bool | None = None


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    text: str
    read: bool
    created_at: datetime


class MyInvitationOut(BaseModel):
    """Приглашение, адресованное текущему пользователю (ТЗ: в приглашении
    видны название, даты, данные администратора и id соревнования)."""

    invite_id: int
    competition_id: int
    competition_name: str
    dates: str
    place: str
    admin_name: str
    admin_email: str
    expires_at: datetime


# --------------------------- Статистика по судьям ---------------------------


class JudgeStatEntry(BaseModel):
    participant: str
    category: str
    artistry: int | None  # балл судьи за артистичность
    artistry_final: float | None  # итоговая артистичность
    technique: int | None  # балл судьи за технику
    technique_final: float | None  # итоговая техника
    values: dict[str, int] = Field(default_factory=dict)
    total: int  # итоговый балл судьи
    competition_score: float | None  # соревновательный балл
    criteria_scores: dict[str, float | None] = Field(default_factory=dict)


class JudgeStatsRow(BaseModel):
    judge_id: int
    full_name: str
    email: str
    avg_artistry: float | None
    avg_technique: float | None
    avg_total: float | None
    averages: dict[str, float | None] = Field(default_factory=dict)
    entries: list[JudgeStatEntry]


class ProtocolShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    addresses: list[str] = Field(min_length=1, max_length=20)
    comment: str = Field(default="", max_length=2000)

    @field_validator("addresses")
    @classmethod
    def validate_addresses(cls, values: list[str]) -> list[str]:
        validated = []
        for position, value in enumerate(values, 1):
            try:
                validated.append(normalized_email(value))
            except ValueError as exc:
                raise ValueError(f"Некорректный адрес в строке {position}") from exc
        return validated
