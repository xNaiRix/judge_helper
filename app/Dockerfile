# Production-образ приложения «Помощник судьи» (FastAPI + Uvicorn).
# Собирается с встроенным BuildKit (--mount=type=cache поддерживается по умолчанию).

# ---------- Этап 1: сборка виртуального окружения ----------
FROM python:3.13-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore

WORKDIR /build

COPY requirements.txt ./
# Служебные пакеты Python в базовом образе уязвимы (Trivy, HIGH):
# wheel CVE-2026-24049 (исправлена в 0.46.2), setuptools CVE-2025-47273
# (в 78.1.1), jaraco.context CVE-2026-23949 (в 6.1.0). Обновляем до
# исправленных версий до установки зависимостей.
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install --upgrade "wheel>=0.46.2" "setuptools>=78.1.1" "jaraco.context>=6.1.0" \
    && /opt/venv/bin/pip install -r requirements.txt

# ---------- Этап 2: минимальный runtime ----------
FROM python:3.13-slim AS runtime

# Доверенные прокси: заголовок X-Forwarded-For принимается только от частных
# сетей (шлюз внутри docker-сети). Значение "*" позволяло подменить IP клиента
# и обойти rate limiting (аудит безопасности H-1). Поддержка CIDR-сетей
# требует uvicorn >= 0.30.
ENV FORWARDED_ALLOW_IPS=127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PATH="/opt/venv/bin:$PATH" \
    DATABASE_URL=sqlite:////data/judge_helper.db

# DejaVu нужен для кириллицы в PNG/PDF-отчётах, curl — для HEALTHCHECK.
# libzstd1 — CVE-2026-124851 (HIGH): исправленная версия подтягивается
# из репозитория Debian при явной установке пакета.
# Пакеты OpenSSL обновляются из репозитория Debian для CVE-2026-107494 и CVE-2026-124709.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fonts-dejavu-core curl libzstd1 libssl3t64 openssl openssl-provider-legacy \
    && rm -rf /var/lib/apt/lists/*

# Обновление служебных пакетов Python в системных пакетах runtime-этапа:
# базовый образ содержит уязвимые версии, которые видит Trivy при скане
# готового образа (wheel, setuptools, jaraco.context).
RUN pip install --no-cache-dir --upgrade "wheel>=0.46.2" "setuptools>=78.1.1" "jaraco.context>=6.1.0"

# Непривилегированный пользователь (принцип наименьших прав).
RUN groupadd --gid 1000 app \
    && useradd --uid 1000 --gid app --create-home --home-dir /app \
        --shell /usr/sbin/nologin app

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app src ./src

# Каталог для SQLite-базы: в docker-compose сюда монтируется volume.
RUN mkdir -p /data && chown app:app /data

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

STOPSIGNAL SIGTERM

# Список доверенных прокси берётся из ENV FORWARDED_ALLOW_IPS (см. выше).
CMD ["uvicorn", "judge_helper.asgi:app", \
     "--host", "0.0.0.0", \
     "--no-access-log", \
     "--port", "8000", \
     "--proxy-headers"]
