# Проект по дисциплине «Тестирование и верификация программного кода»

**Приложение «Помощник судьи»** — ИОП-ИТ-24/1 (Глубокая Ирина, Силова Дарья, Тухватуллин Тимур)

Репозиторий содержит полный набор артефактов учебного проекта: требования, тест-план с тест-кейсами, систему управления тестированием (TestY — self-hosted аналог testIT), упрощённое приложение и автотесты, встроенные в CI/CD, а также документацию.

## Состав проекта

| Артефакт | Где находится |
| :--- | :--- |
| Техническое задание (список требований) | [`docs/development/requirements/ТЗ.md`](docs/development/requirements/ТЗ.md) |
| План тестирования (тест-кейсы, NFR, UAT) | [`docs/development/testing/план_тестирования.md`](docs/development/testing/план_тестирования.md) |
| Распределение задач тестирования | [`docs/development/testing/распределение_задач.xlsx`](docs/development/testing/распределение_задач.xlsx) |
| TMS TestY (аналог testIT) + руководства | [`testy/`](testy), [`docs/development/instructions/testy_руководство.md`](docs/development/instructions/testy_руководство.md), [`docs/development/instructions/testy_руководство_тестировщика.md`](docs/development/instructions/testy_руководство_тестировщика.md) |
| **Приложение (FastAPI + веб-интерфейс)** | [`app/`](app) — [README](app/README.md): полный функционал ТЗ |
| **Сетевой доступ и HTTPS** | [`Caddyfile`](Caddyfile) — HTTPS-шлюз, [`deploy.cmd`](deploy.cmd) и [`deploy.ps1`](deploy.ps1) — запуск с автоподхватом IP; руководство — [`docs/development/instructions/доступ_по_локальной_сети_и_https.md`](docs/development/instructions/доступ_по_локальной_сети_и_https.md) |
| **Автотесты** | [`app/tests/`](app/tests) — 211 тестов, покрытие 97% |
| **CI/CD** | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (GitHub Actions) |
| Онбординг команды (погружение за 2 часа) | [`docs/development/instructions/онбординг_за_2_часа.md`](docs/development/instructions/онбординг_за_2_часа.md) |
| Архитектура: C4, развёртывание, ER, состояния, CI/CD, GitHub | [`docs/development/architecture/README.md`](docs/development/architecture/README.md) |
| Документация приложения | [`docs/development/architecture/документация_приложения.md`](docs/development/architecture/документация_приложения.md) |
| Руководство пользователя | [`docs/development/user-flow/руководство_пользователя.md`](docs/development/user-flow/руководство_пользователя.md) |
| Реестр дефектов (Test Incident Report) | [`docs/development/testing/баг_репорты.md`](docs/development/testing/баг_репорты.md) |
| Итоговый отчёт о тестировании (Test Summary Report) | [`docs/development/testing/отчёт_о_тестировании.md`](docs/development/testing/отчёт_о_тестировании.md) |
| Вся документация: индекс разделов и правила ведения | [`docs/README.md`](docs/README.md) |
| Подготовка к защите: план, сценарий, демонстрации | [`docs/defense/README.md`](docs/defense/README.md), [`docs/defense/roadmap.md`](docs/defense/roadmap.md) |

## Как это связано

1. **Требования** зафиксированы в ТЗ; по ним составлен риск-ориентированный **план тестирования** (196 функциональных кейсов + NFR + UAT).
2. Тест-кейсы заведены в **TestY** (self-hosted TMS, развёрнут в `testy/` через Docker; наполнение выполняется вручную через веб-интерфейс), исполнители и сроки назначены из `docs/development/testing/распределение_задач.xlsx`. Задачи дублируются в таск-трекере (YouGile/Jira) по [руководству](docs/development/instructions/testy_руководство.md).
3. **Приложение** — реализация ТЗ (FastAPI + SQLAlchemy + SQLite): JWT-авторизация с подтверждением email и восстановлением пароля, соревнования с автоудалением через год, приглашения, участники с защитой от дублей ФИО, оценки 0..10 с офлайн-синхронизацией (LWW), результаты с banker's rounding, уведомления с настройками, аудит-лог, отчёты CSV/PNG/PDF, статистика по судьям, rate limiting.
4. **Автотесты** (pytest) покрывают приложение на 97% (порог ТЗ — 80%) и привязаны к группам тест-кейсов плана.
5. **CI/CD**: на каждый push/PR — ruff-линт, тесты (Python 3.11) с отчётами покрытия и junit, smoke-проверка; после успеха собирается Docker-образ, проходит smoke-тест в контейнере, сканируется Trivy и публикуется в GitHub Container Registry (ветка `main`, теги `v*`). Trivy — сканер уязвимостей: находка уровня CRITICAL/HIGH внутри образа завершает сборку с ошибкой (`exit-code: 1`), публикация не выполняется; отчёт в формате SARIF попадает во вкладку Security репозитория.

## Быстрый старт

```bash
# приложение + тесты
cd app
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m uvicorn judge_helper.asgi:app --reload --app-dir src   # веб-интерфейс: http://127.0.0.1:8000/
pytest --cov=judge_helper --cov-report=term-missing              # 179 тестов, Swagger: /docs

# приложение в Docker (сборка локально, только HTTP)
cd app && docker compose up --build   # http://127.0.0.1:8000/

# приложение из готового образа GHCR (после зелёного CI) — одна команда
# один раз: создайте .env в корне со строками
#   JUDGE_IMAGE=ghcr.io/xnairix/judge_helper/judge-helper:latest
#   APP_PORT=8000          (порт HTTP; при ошибке «ports are not available» взять другой)
#   APP_HTTPS_PORT=8001    (порт HTTPS; диапазоны портов Windows проверяются командой
#                           netsh interface ipv4 show excludedportrange protocol=tcp)
deploy.cmd                                          # подхватит текущий IP, обновит сертификат,
                                                    # поднимет оба контейнера (HTTP + HTTPS-шлюз)
# либо напрямую, без проверки IP:
docker compose -f docker-compose.deploy.yml up -d   # миграции применяются автоматически

# TestY (TMS)
cd ../testy && docker compose up -d                               # http://localhost
```
