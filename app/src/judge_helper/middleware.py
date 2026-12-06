"""HTTP-middleware: request_id, RELEASE-логи без ПД, rate limiting по IP.

RELEASE-логи содержат только технические данные: request_id, endpoint (путь),
method, status_code, duration_ms. Без email, ФИО, оценок, токенов и IP (ТЗ).

Хранилища ограничителей ограничены по числу ключей (защита от исчерпания
памяти при подделке адресов, см. аудит безопасности H-2): при превышении
лимита ключей вытесняется самая старая по вставке запись.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import deque
from contextvars import ContextVar

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

request_id_var: ContextVar[str] = ContextVar("request_id", default="")

logger = logging.getLogger("judge_helper.release")

_DEFAULT_MAX_KEYS = 10_000


class _BoundedBuckets:
    """Словарь «ключ → deque» с ограничением числа ключей.

    При превышении ``max_keys`` вытесняется самая старая по вставке запись.
    """

    def __init__(self, max_keys: int = _DEFAULT_MAX_KEYS):
        self.max_keys = max(1, max_keys)
        self._buckets: dict[str, deque] = {}

    def bucket(self, key: str) -> deque:
        found = self._buckets.get(key)
        if found is not None:
            return found
        if len(self._buckets) >= self.max_keys:
            oldest = next(iter(self._buckets))
            self._buckets.pop(oldest, None)
        created: deque = deque()
        self._buckets[key] = created
        return created

    def clear(self) -> None:
        self._buckets.clear()


class RateLimiter:
    """Скользящее окно: не более limit запросов в window секунд с одного IP."""

    def __init__(
        self, limit: int, window_seconds: float = 60.0, max_keys: int = _DEFAULT_MAX_KEYS
    ):
        self.limit = limit
        self.window = window_seconds
        self._hits = _BoundedBuckets(max_keys)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._hits.bucket(key)
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


class LoginThrottler:
    """Не более max_attempts неудачных входов за window минут (по email+IP)."""

    def __init__(
        self, max_attempts: int, window_minutes: float, max_keys: int = _DEFAULT_MAX_KEYS
    ):
        self.max_attempts = max_attempts
        self.window = window_minutes * 60
        self._fails = _BoundedBuckets(max_keys)

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._fails.bucket(key)
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        return len(bucket) >= self.max_attempts

    def register_failure(self, key: str) -> None:
        self._fails.bucket(key).append(time.monotonic())

    def reset(self) -> None:
        self._fails.clear()


def register_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_pipeline(request: Request, call_next):
        trace_id = uuid.uuid4().hex
        request_id = trace_id[:12]
        request_id_var.set(request_id)

        # Rate limit: суммарно все типы запросов с одного IP (ТЗ)
        limiter: RateLimiter = request.app.state.rate_limiter
        ip = request.client.host if request.client else "unknown"
        if not limiter.allow(ip):
            logger.info(
                "request_id=%s trace_id=%s endpoint=%s method=%s status_code=429 "
                "error_code=RATE_LIMIT duration_ms=0",
                request_id,
                trace_id,
                "/rate-limited",
                request.method,
            )
            return JSONResponse(
                status_code=429,
                content={"detail": "Превышен лимит запросов (100 в минуту с одного IP)"},
                headers={"X-Request-ID": request_id, "X-Trace-ID": trace_id},
            )

        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000

        # RELEASE-лог: только технические данные, без ПД
        logger.info(
            "request_id=%s trace_id=%s endpoint=%s method=%s status_code=%s "
            "duration_ms=%.1f error_code=%s",
            request_id,
            trace_id,
            getattr(request.scope.get("route"), "path", "/"),
            request.method,
            response.status_code,
            duration_ms,
            f"HTTP_{response.status_code}" if response.status_code >= 400 else "-",
        )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Trace-ID"] = trace_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path in ("/", "/index.html"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'"
            )
        elif request.url.path.startswith(("/auth/", "/competitions", "/notifications")):
            response.headers["Cache-Control"] = "no-store"
        return response
