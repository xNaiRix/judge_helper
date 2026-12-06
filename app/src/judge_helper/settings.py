"""Конфигурация приложения (env-переменные, безопасные значения по умолчанию).

Правила безопасности:

* ``APP_SECRET_KEY`` не имеет литерального значения по умолчанию.
  Если переменная не задана:
    - при ``APP_ENV=production`` запуск приложения завершается ошибкой
      (fail-fast — секрет подписи JWT обязан задаваться явно);
    - в dev/test генерируется временный случайный секрет на время процесса
      (сессии сбрасываются при перезапуске — это приемлемо для локальной
      разработки, но не для эксплуатации).
  Минимальная длина заданного секрета — 32 символа.

* ``ECHO_EMAIL_TOKENS`` по умолчанию выключен: токены подтверждения email
  и сброса пароля никогда не возвращаются в ответе API, если флаг не включён
  явно (демо-стенд или автотесты). В production включение флага запрещено.
"""

from __future__ import annotations

import logging
import os
import secrets

logger = logging.getLogger("judge_helper.settings")

_MIN_SECRET_LENGTH = 32


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    """Конфигурация читается из окружения один раз при создании экземпляра."""

    def __init__(self) -> None:
        # --- Окружение ---
        self.APP_ENV: str = os.environ.get("APP_ENV", "development").strip().lower()

        # --- Безопасность / JWT ---
        self.SECRET_KEY: str = self._resolve_secret_key()
        self.ACCESS_TOKEN_TTL_MIN: int = int(
            os.environ.get("ACCESS_TOKEN_TTL_MIN", "480")
        )  # 8 часов
        self.REFRESH_TOKEN_TTL_DAYS: int = int(os.environ.get("REFRESH_TOKEN_TTL_DAYS", "30"))

        self.SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
        self.SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
        self.SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "").strip()
        self.SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
        self.APP_PUBLIC_URL = os.environ.get("APP_PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/")
        self.SMTP_ENABLED = bool(self.SMTP_USERNAME and self.SMTP_PASSWORD)

        # --- Демо-режим: эхо токенов из «писем» (по умолчанию ВЫКЛЮЧЕН) ---
        self.ECHO_EMAIL_TOKENS: bool = _flag("ECHO_EMAIL_TOKENS", default="0")
        if self.ECHO_EMAIL_TOKENS and self.APP_ENV == "production":
            raise RuntimeError(
                "ECHO_EMAIL_TOKENS=1 запрещён при APP_ENV=production: "
                "токены сброса пароля не должны возвращаться в ответе API"
            )

        # --- Rate limiting ---
        self.RATE_LIMIT_PER_MIN: int = int(os.environ.get("RATE_LIMIT_PER_MIN", "100"))
        self.LOGIN_MAX_ATTEMPTS: int = 5  # неудачных попыток входа…
        self.LOGIN_WINDOW_MIN: int = 15  # …за 15 минут (ТЗ)

        # --- Сроки (ТЗ) ---
        self.INVITE_TTL_DAYS: int = 7  # приглашение — 1 неделя
        self.RESET_TTL_HOURS: int = 24  # ссылка сброса пароля — 24 часа
        self.AUDIT_RETENTION_DAYS: int = 180  # аудит-лог — 6 месяцев
        self.COMPETITION_AUTODELETE_DAYS: int = 365  # автоудаление через год после завершения

        # --- Логи ---
        self.DEBUG: bool = self.APP_ENV != "production" and _flag("APP_DEBUG")

    def _resolve_secret_key(self) -> str:
        """Возвращает секрет подписи JWT или завершает запуск (fail-fast)."""
        env_value = os.environ.get("APP_SECRET_KEY", "").strip()
        if env_value:
            if len(env_value) < _MIN_SECRET_LENGTH:
                raise RuntimeError(
                    "APP_SECRET_KEY слишком короткий (минимум "
                    f"{_MIN_SECRET_LENGTH} символов). Сгенерируйте надёжный секрет: "
                    'python -c "import secrets; print(secrets.token_urlsafe(48))"'
                )
            return env_value

        if self.APP_ENV == "production":
            raise RuntimeError(
                "APP_SECRET_KEY не задан: в production запуск запрещён. "
                "Сгенерируйте секрет: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))" '
                "и задайте его через переменную окружения или файл .env"
            )

        ephemeral = secrets.token_urlsafe(48)
        logger.warning(
            "APP_SECRET_KEY не задан — используется временный случайный секрет "
            "(все сессии сбросятся при перезапуске). Задайте APP_SECRET_KEY."
        )
        return ephemeral


settings = Settings()
