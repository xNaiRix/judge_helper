# 2. C4-контейнеры: исполняемые единицы и их связи

**Назначение диаграммы.** Показать, из каких **контейнеров** (процессов, сервисов, хранилищ)
состоит система и как они общаются. Уровень C4 L2 отвечает на вопрос «что запускается и по каким
протоколам взаимодействует».

**Источники:** `app/Dockerfile`, `app/docker-compose.yml`, `docker-compose.deploy.yml`,
`app/src/judge_helper/asgi.py`, `testy/docker-compose-dev.yml`, `testy/nginx/testy-dev.conf.template`.

## Диаграмма

```mermaid
flowchart TB
    subgraph people["Люди"]
        judge["Судья"]
        admin["Администратор соревнования"]
        qa["QA-инженер"]
        dev["Разработчик команды"]
    end

    subgraph app["Система «Помощник судьи»"]
        ui["Веб-интерфейс<br/><i>[Container: HTML+JS, статика]</i><br/>раздаётся по /"]
        api["API-приложение<br/><i>[Container: Python 3.11 / FastAPI / uvicorn]</i><br/>порт 8000 внутри контейнера"]
        gw["HTTPS-шлюз<br/><i>[Container: Caddy]</i><br/>8443 внутри, APP_HTTPS_PORT снаружи"]
        db[("Хранилище SQLite<br/><i>[Container: файл judge_helper.db]</i><br/>volume /data")]
        certs[("Сертификат и ключ<br/><i>[Storage: volume certs]</i><br/>cert.pem, key.pem")]
        ui -->|"JSON + Bearer JWT<br/>HTTP"| api
        api -->|"SQLAlchemy<br/>транзакции"| db
        gw -->|"reverse proxy<br/>HTTP внутри сети Docker"| api
        gw --- certs
    end

    subgraph gh["GitHub (внешняя система)"]
        actions["GitHub Actions<br/><i>[Container: runner ubuntu-latest]</i><br/>lint, тесты, smoke, сборка"]
        ghcr["GHCR<br/><i>[Container: реестр образов]</i><br/>ghcr.io/xnairix/judge_helper/judge-helper"]
        actions -->|"docker push<br/>Registry API v2"| ghcr
    end

    subgraph testy["TestY (внешняя система, self-hosted)"]
        tnginx["nginx<br/><i>[Container: nginx 1.25.1]</i><br/>порт 80"]
        tfront["Frontend<br/><i>[Container: Vite dev server]</i><br/>порт 3000"]
        tback["Backend<br/><i>[Container: Django + gunicorn]</i><br/>порт 8000 внутри, 8301 снаружи"]
        tpool["PgBouncer<br/><i>[Container: пул соединений]</i><br/>порт 5436"]
        tdb[("PostgreSQL<br/><i>[Container: 14.5]</i><br/>порт 5435")]
        tredis[("Redis<br/><i>[Container: кэш/очереди]</i><br/>порт 6380")]
        tcelery["Celery<br/><i>[Container: фоновые задачи]</i><br/>без внешнего порта"]
        tnginx -->|"/ → proxy"| tfront
        tnginx -->|"/api, /admin, /swagger<br/>→ proxy"| tback
        tback -->|"SQL"| tpool
        tpool -->|"SQL"| tdb
        tback -->|"кэш, брокер"| tredis
        tcelery -->|"очередь"| tredis
        tcelery -->|"SQL"| tpool
    end

    judge -->|"HTTPS через шлюз<br/>или HTTP локально"| gw
    admin -->|"HTTPS через шлюз<br/>или HTTP локально"| gw
    qa -->|"HTTPS"| tnginx
    dev -->|"git push<br/>HTTPS"| actions
    ghcr -.->|"docker pull<br/>при деплое"| api
    qa -.->|"заведение кейсов<br/>веб-интерфейс"| tback
```

## Таблица контейнеров

| Контейнер | Технология | Ответственность | Порты | Состояние |
| :--- | :--- | :--- | :--- | :--- |
| **Веб-интерфейс** | HTML + JavaScript, статические файлы | Единственный клиент API в поставке: формы, таблицы, вызовы REST | Внутри API-приложения (маршрут `/`) | Файлы в образе |
| **API-приложение** | Python 3.11, FastAPI, uvicorn | Авторизация, бизнес-правила, отчёты, аудит | 8000 (внутри), `APP_PORT` наружу (в текущей конфигурации 8000) | Файл SQLite в volume |
| **HTTPS-шлюз** | Caddy 2 (alpine) | Приём HTTPS, расшифровка TLS, передача запросов приложению; единая точка входа из локальной сети | 8443 (внутри), `APP_HTTPS_PORT` наружу (в текущей конфигурации 8001) | Конфигурация — `Caddyfile` |
| **Хранилище SQLite** | SQLite | Постоянные данные: 11 таблиц (см. [07-data-model.md](07-data-model.md)) | — | Volume `judge_data` |
| **Сертификат и ключ HTTPS** | Самоподписанный X.509 | Подтверждение имени сервера и шифрование соединения | — | Volume `judge-helper-demo_certs` |
| **GitHub Actions** | Ubuntu runner | Линт, тесты, smoke, сборка и публикация образа | — | Временный раннер |
| **GHCR** | Docker Registry v2 | Хранение версий образа (`latest`, ветки, `sha-*`, semver) | — | Внешний сервис |
| **nginx (TestY)** | nginx 1.25.1 | Единая точка входа TestY: статика, прокси на frontend и backend, документация `/docs/` | 80 (dev), 80/443 (prod) | Конфигурация в `testy/nginx/` |
| **Frontend (TestY)** | Node 18, Vite | Интерфейс TestY; в dev-режиме — dev-сервер с горячей перезагрузкой | 3000 | Код в `testy/frontend` |
| **Backend (TestY)** | Django, gunicorn, UvicornWorker | REST API TestY, кейсы, планы, прогоны | 8000 внутри, 8301 наружу | PostgreSQL |
| **PgBouncer (TestY)** | PgBouncer | Пул соединений к PostgreSQL | 5436 | — |
| **PostgreSQL (TestY)** | PostgreSQL 14.5 | Данные TestY | 5435 | Volume `volumes/pg-data` |
| **Redis (TestY)** | Redis | Кэш и брокер задач Celery | 6380 | Volume `volumes/redis_data` |
| **Celery (TestY)** | Celery worker | Фоновые задачи TestY | — | Redis + PostgreSQL |

## Пояснения к связям

1. **Веб-интерфейс и API — один контейнер.** В `main.py` статика монтируется в то же
   FastAPI-приложение (`app.mount("/", StaticFiles(...))`), поэтому отдельного веб-сервера
   в поставке приложения нет. На схеме они разделены как два C4-контейнера по роли
   (клиент и сервер), но физически запускаются одним процессом uvicorn.
2. **JWT — единственный механизм авторизации между Веб-интерфейсом и API.** Токен передаётся
   в заголовке `Authorization: Bearer <access-токен>`; проверка выполняется в `deps.py`.
3. **HTTPS-шлюз — единственная точка входа из локальной сети.** Контейнер `gateway` принимает
   защищённые подключения на `APP_HTTPS_PORT`, расшифровывает их и передаёт запросы приложению
   по HTTP внутри внутренней сети Docker, которая из локальной сети недоступна. Прямой доступ
   по HTTP (`APP_PORT`) остаётся для отладки на самом ноутбуке; при демонстрации с чужих
   устройств используется только HTTPS-адрес. Сертификат самоподписанный и хранится в томе
   `certs`, поэтому переживает пересоздание контейнера. Подробности —
   [`../instructions/доступ_по_локальной_сети_и_https.md`](../instructions/доступ_по_локальной_сети_и_https.md).
4. **TestY — отдельная система со своим стеком.** nginx проксирует `/` на frontend (3000),
   а `/api`, `/admin`, `/swagger` — на backend (8000 внутри контейнера). Наружу backend
   опубликован на **8301**, потому что порты из диапазона 8000-х на этом ноутбуке попадают
   в зарезервированные Windows-диапазоны (подробности — [04-deployment.md](04-deployment.md)).
5. **Образ из GHCR — артефакт поставки приложения.** Локальный деплой не собирает код заново,
   а скачивает готовый образ (`pull_policy: always`) — см. [09-cicd.md](09-cicd.md).
6. **Кейсы в TestY заводятся вручную через веб-интерфейс.** База данных TestY напрямую
   не изменяется: это сохраняет независимость от её внутренней схемы и от версии системы.

## Границы доверия на этом уровне

| Граница | Что пересекает | Защита |
| :--- | :--- | :--- |
| Браузер → HTTPS-шлюз | Логин/пароль, JWT, данные соревнований | TLS с сертификатом (самоподписанный, устанавливается на устройство вручную) |
| HTTPS-шлюз → API-приложение | Расшифрованные HTTP-запросы | Изолированная внутренняя сеть Docker; порт 8000 не публикуется как единственная точка входа |
| API-приложение → Хранилище SQLite | SQL-запросы через SQLAlchemy | Параметризованные запросы ORM, файл БД доступен только контейнеру |
| Разработчик → GitHub | Код, коммиты, ветки | Аутентификация GitHub (HTTPS + токен/credential manager) |
| GitHub Actions → GHCR | Образ контейнера | `GITHUB_TOKEN` с правами `packages: write` |
| GHCR → Локальный деплой | Образ контейнера | Публичный пакет или `docker login ghcr.io` |

## Связь со следующими диаграммами

- Внутреннее устройство API-приложения — [03-c4-components.md](03-c4-components.md).
- Порты, адреса и размещение — [04-deployment.md](04-deployment.md).
- Жизненный цикл запроса и синхронизации — [05-sequences.md](05-sequences.md).
