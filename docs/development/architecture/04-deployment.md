# 4. Схема развёртывания

**Назначение диаграммы.** Показать, где физически выполняются компоненты: на ноутбуке команды
(Windows + Docker Desktop/WSL2), в облаке GitHub и в локальном стеке TestY. Схема отвечает
на вопросы «какой порт открыт», «откуда берётся сертификат для HTTPS», «где лежат данные»
и «что происходит при запуске».

**Источники:** `docker-compose.deploy.yml`, `Caddyfile`, `deploy.cmd`, `deploy.ps1`,
`app/docker-compose.yml`, `app/Dockerfile`, `testy/docker-compose-dev.yml`,
`docs/development/instructions/доступ_по_локальной_сети_и_https.md`,
`docs/development/instructions/testy_руководство.md` (разделы 3, 4.3).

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
                gw["HTTPS-шлюз Caddy<br/><i>[Container: caddy:2-alpine]</i><br/>8443 внутри, APP_HTTPS_PORT снаружи"]
                appc["API-приложение + Веб-интерфейс<br/><i>[Container: образ из GHCR]</i><br/>8000 внутри, APP_PORT снаружи"]
                vol[("Volume judge_data<br/><i>[Storage]</i><br/>judge_helper.db")]
                certs[("Volume certs<br/><i>[Storage]</i><br/>cert.pem + key.pem")]
                gw -->|"HTTP внутри сети Docker"| appc
                appc --- vol
                gw --- certs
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

        browser["Браузер на ноутбуке<br/><i>[Внешний]</i>"]
        lan["Телефон или ноутбук коллеги<br/>в той же сети Wi-Fi<br/><i>[Внешний]</i>"]
        browser -->|"https://127.0.0.1:8001"| gw
        browser -->|"http://127.0.0.1:8000"| appc
        browser -->|"http://127.0.0.1"| tng
        lan -->|"https://имя.local:8001<br/>https://IP:8001"| gw
    end

    registry -.->|"docker pull<br/>(pull_policy: always)"| appc
    devpc["Разработчик"] -->|"git push"| repo
    devpc -->|"запуск тестов"| venv
```

## Таблица портов и адресов

Порты приложения задаются переменными в файле `.env` в корне репозитория; в таблице указаны
значения из текущей конфигурации.

| Компонент | Адрес на ноутбуке | Порт внутри | Порт снаружи | Примечание |
| :--- | :--- | :--- | :--- | :--- |
| **HTTPS-шлюз (локальный деплой)** | https://127.0.0.1:8001 | 8443 | **`APP_HTTPS_PORT`** (8001) | Контейнер `gateway`, образ `caddy:2-alpine`; наружу публикуется только он |
| **Приложение по HTTPS (из сети)** | https://<имя-компьютера>.local:8001 | 8443 | **`APP_HTTPS_PORT`** | Имя разрешается по mDNS; не зависит от смены IP |
| **Приложение по HTTPS (прямой IP)** | https://<IP-адрес>:8001 | 8443 | **`APP_HTTPS_PORT`** | Требует актуального IP в сертификате |
| **API-приложение (локальный деплой)** | http://127.0.0.1:8000 | 8000 | **`APP_PORT`** (8000) | Образ из GHCR; доступно и по сети, но без шифрования |
| **API-приложение (venv, разработка)** | http://127.0.0.1:8000 | 8000 | **8000** | Запуск uvicorn напрямую; по умолчанию слушает только этот компьютер |
| **TestY: nginx** | http://127.0.0.1 | 80 | **80** | Dev-режим; в prod — 80/443 с TLS |
| **TestY: frontend** | http://127.0.0.1:3000 | 3000 | **3000** | Vite dev server |
| **TestY: backend** | http://127.0.0.1:8301 | 8000 | **8301** | Swagger: `/api/v2/swagger/` |
| **TestY: PostgreSQL** | 127.0.0.1:5435 | 5432 | **5435** | Данные в `volumes/pg-data` |
| **TestY: PgBouncer** | 127.0.0.1:5436 | 5432 | **5436** | Пул соединений |
| **TestY: Redis** | 127.0.0.1:6380 | 6379 | **6380** | Кэш и брокер Celery |

### Почему номера портов «плавают»

Windows резервирует диапазоны портов для Hyper-V и WSL2 и **пересоздаёт их при каждой загрузке
системы**. Диапазон, свободный вчера, сегодня может оказаться закрытым, и наоборот. Поэтому:

- номера портов приложения вынесены в `.env` и меняются без правки файлов проекта;
- признак проблемы — ошибка Docker `ports are not available … forbidden by its access permissions`;
- проверка занятых диапазонов: `netsh interface ipv4 show excludedportrange protocol=tcp`;
- в истории проекта приложение уже переезжало с 8000 на 8300, а затем обратно на 8000,
  когда диапазоны сдвинулись; backend TestY закреплён на 8301 из тех же соображений.

## Что происходит при локальном деплое (пошагово)

1. Разработчик выполняет `git push`; GitHub Actions собирает и публикует образ в GHCR.
2. На ноутбуке в корне репозитория лежит `.env` с переменными:
   `JUDGE_IMAGE=ghcr.io/xnairix/judge_helper/judge-helper:latest`, `APP_PORT=8000`,
   `APP_HTTPS_PORT=8001`.
3. Запуск: `deploy.cmd` (рекомендуется) либо напрямую
   `docker compose -f docker-compose.deploy.yml up -d`.
4. Скрипт `deploy.ps1` определяет текущий IPv4-адрес ноутбука в сети Wi-Fi, сверяет его
   с адресами в сертификате и при расхождении перевыпускает сертификат, обновляет копию
   `deploy-certs/judge-helper.crt` и пересоздаёт шлюз.
5. Compose скачивает свежий образ (`pull_policy: always`), создаёт volume `judge_data`
   и `certs`, поднимает контейнеры `app` и `gateway`.
6. **При старте приложения выполняются миграции**: `create_all` создаёт отсутствующие таблицы,
   `run_simple_migrations` добавляет недостающие колонки в базы ранних версий. Отдельного шага
   «применить миграции» не требуется.
7. Проверка готовности: `GET /health` → `{"status":"ok"}`; контейнер `app` получает статус
   `healthy` по встроенному healthcheck. Проверка через шлюз:
   `curl -k https://127.0.0.1:8001/health`.

## HTTPS-шлюз и сертификат

| Аспект | Решение |
| :--- | :--- |
| Терминация TLS (расшифровка защищённого соединения) | Контейнер `gateway` (Caddy), конфигурация — `Caddyfile` |
| Сертификат | Самоподписанный, выпускается утилитой `openssl` в отдельном контейнере, срок 825 дней |
| Хранение | Volume `judge-helper-demo_certs`: `cert.pem` и `key.pem` |
| Имена в сертификате (SAN) | `localhost`, `127.0.0.1`, имя компьютера, `<имя>.local`, текущий IPv4 |
| Копия для устройств | `deploy-certs/judge-helper.crt`; каталог исключён в `.gitignore` |
| Перевыпуск | Автоматически командой `deploy.cmd` при смене IP; вручную — команда в шапке `Caddyfile` |
| Доверие на устройствах | Сертификат устанавливается вручную; до установки браузер показывает предупреждение, соединение при этом зашифровано |

Подробная инструкция по доступу из сети, установке сертификата и разбору проблем —
[`../instructions/доступ_по_локальной_сети_и_https.md`](../instructions/доступ_по_локальной_сети_и_https.md).

## Размещение данных

| Данные | Где хранятся | Переживают пересоздание контейнера |
| :--- | :--- | :--- |
| БД приложения (`judge_helper.db`) | Volume `judge_data` → `/data` | Да |
| Сертификат и ключ HTTPS | Volume `judge-helper-demo_certs` → `/certs` | Да |
| Копия сертификата для устройств | `deploy-certs/judge-helper.crt` на диске | Да (не в git) |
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
