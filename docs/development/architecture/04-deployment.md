# 4. Схема развёртывания

**Назначение диаграммы.** Показать, где физически выполняются компоненты: на ноутбуке команды
(Windows + Docker Desktop/WSL2), в облаке GitHub и в локальном стеке TestY. Схема отвечает
на вопросы «какой порт открыт», «где лежат данные» и «что происходит при запуске».

**Источники:** `docker-compose.deploy.yml`, `app/docker-compose.yml`, `app/Dockerfile`,
`testy/docker-compose-dev.yml`, `docs/development/instructions/testy_руководство.md` (разделы 3, 4.3),
`docs/development/instructions/онбординг_за_2_часа.md` (блок 5).

## Диаграмма

```mermaid
flowchart TB
    subgraph cloud["Облако: GitHub (внешняя система)"]
        repo["Репозиторий xNaiRix/judge_helper<br/><i>[Storage: Git]</i>"]
        runner["GitHub Actions runner<br/><i>[Container: ubuntu-latest]</i>"]
        registry["GHCR<br/><i>[Registry]</i><br/>judge-helper:latest"]
        repo -->|"событие push / PR"| runner
        runner -->|"docker push"| registry
    end

    subgraph laptop["Ноутбук команды (Windows 11)"]
        subgraph docker["Docker Desktop (WSL2)"]
            subgraph deploy["Стек «Локальный деплой» (docker-compose.deploy.yml)"]
                appc["API-приложение + Веб-интерфейс<br/><i>[Container: образ из GHCR]</i><br/>8300 → 8000"]
                vol[("Volume judge_data<br/><i>[Storage]</i><br/>judge_helper.db")]
                appc --- vol
            end

            subgraph tstack["Стек TestY (docker-compose-dev.yml)"]
                tng["nginx<br/>80"]
                tfe["Frontend (Vite)<br/>3000"]
                tbe["Backend (Django)<br/>8301 → 8000"]
                tpg[("PostgreSQL<br/>5435")]
                tpb["PgBouncer<br/>5436"]
                tred[("Redis<br/>6380")]
                tcel["Celery"]
                tng --> tfe
                tng --> tbe
                tbe --> tpb --> tpg
                tbe --> tred
                tcel --> tred
                tcel --> tpb
            end
        end

        subgraph devzone["Рабочее окружение разработчика (без Docker)"]
            venv["Python venv<br/>uvicorn --app-dir src<br/>порт 8000"]
            pytest["pytest + coverage<br/>211 тестов, 97%"]
            venv --- pytest
        end

        browser["Браузер<br/><i>[Внешний]</i>"]
        browser -->|"http://127.0.0.1:8300"| appc
        browser -->|"http://127.0.0.1"| tng
    end

    registry -.->|"docker pull<br/>(pull_policy: always)"| appc
    devpc["Разработчик"] -->|"git push"| repo
    devpc -->|"запуск тестов"| venv
```

## Таблица портов и адресов

| Компонент | Адрес на ноутбуке | Порт внутри | Порт снаружи | Примечание |
| :--- | :--- | :--- | :--- | :--- |
| **API-приложение (локальный деплой)** | http://127.0.0.1:8300 | 8000 | **8300** | Образ из GHCR; `APP_PORT` в `.env` |
| **API-приложение (venv, разработка)** | http://127.0.0.1:8000 | 8000 | **8000** | Запуск uvicorn напрямую |
| **TestY: nginx** | http://127.0.0.1 | 80 | **80** | Dev-режим; в prod — 80/443 с TLS |
| **TestY: frontend** | http://127.0.0.1:3000 | 3000 | **3000** | Vite dev server |
| **TestY: backend** | http://127.0.0.1:8301 | 8000 | **8301** | Swagger: `/api/v2/swagger/` |
| **TestY: PostgreSQL** | 127.0.0.1:5435 | 5432 | **5435** | Данные в `volumes/pg-data` |
| **TestY: PgBouncer** | 127.0.0.1:5436 | 5432 | **5436** | Пул соединений |
| **TestY: Redis** | 127.0.0.1:6380 | 6379 | **6380** | Кэш и брокер Celery |

### Почему не 8000/8001/8080

Windows резервирует диапазоны портов для Hyper-V/WSL2. На этом ноутбуке зарезервированы,
в частности, **7922–8221**, поэтому:

- приложение переведено с 8000 на **8300**;
- backend TestY переведён с 8001 на **8301**.

Проверка диапазонов: `netsh interface ipv4 show excludedportrange protocol=tcp`.
Симптом при попытке занять зарезервированный порт: `ports are not available … forbidden by its
access permissions` (подробно — `docs/development/instructions/testy_руководство.md`, раздел 4.3).

## Что происходит при локальном деплое (пошагово)

1. Разработчик выполняет `git push`; GitHub Actions собирает и публикует образ в GHCR.
2. На ноутбуке в корне репозитория лежит `.env`:
   `JUDGE_IMAGE=ghcr.io/xnairix/judge_helper/judge-helper:latest` и `APP_PORT=8300`.
3. Запуск одной командой: `docker compose -f docker-compose.deploy.yml up -d`.
4. Compose скачивает свежий образ (`pull_policy: always`), создаёт volume `judge_data`,
   поднимает контейнер.
5. **При старте приложения выполняются миграции**: `create_all` создаёт отсутствующие таблицы,
   `run_simple_migrations` добавляет недостающие колонки в базы ранних версий. Отдельного шага
   «применить миграции» не требуется.
6. Проверка готовности: `GET /health` → `{"status":"ok"}`; контейнер получает статус `healthy`
   по встроенному healthcheck.

## Размещение данных

| Данные | Где хранятся | Переживают пересоздание контейнера |
| :--- | :--- | :--- |
| БД приложения (`judge_helper.db`) | Volume `judge_data` → `/data` | Да |
| Данные TestY (PostgreSQL) | Bind-mount `testy/volumes/pg-data` | Да |
| Redis TestY | Bind-mount `testy/volumes/redis_data` | Да |
| Исходный код TestY | Bind-mount `testy/backend/testy` (dev) | Да (это код, не данные) |
| Образы контейнеров | Локальный кэш Docker | Перекачиваются из GHCR |

## Отличия dev- и prod-развёртывания TestY

| Аспект | Dev (`docker-compose-dev.yml`) | Prod (`docker-compose.yml`) |
| :--- | :--- | :--- |
| Frontend | Vite dev server с горячей перезагрузкой (3000) | Собранная статика, раздаётся nginx |
| Backend | Django development settings, код смонтирован | Production settings, код в образе |
| TLS | Нет, только HTTP (80) | HTTPS (80/443), самоподписанные сертификаты `testy/nginx/certs/` |
| Ресурсы | Подходит для ноутбука | Лимит памяти 4 ГБ; на ноутбуке воркеры могут убиваться по OOM |

Для учебной демонстрации используется **dev-стек**: он легче и не требует TLS-сертификатов.

## Связь со следующими диаграммами

- Процесс сборки образа — [09-cicd.md](09-cicd.md).
- Ошибки сети, DNS и доступа при работе с GitHub — [10-github-integration.md](10-github-integration.md).
- Сценарий «push → образ → запуск» во времени — [05-sequences.md](05-sequences.md), сценарий 5.
