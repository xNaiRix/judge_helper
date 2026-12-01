# 9. Схема CI/CD

**Назначение.** Показать полный путь изменения кода: от `git push` до работающего контейнера
на ноутбуке. Схема отражает фактический workflow `.github/workflows/ci.yml` (GitHub Actions).

## Общая схема пайплайна

```mermaid
flowchart TB
    trig["События запуска<br/>push в любую ветку<br/>pull_request<br/>тег v*<br/>workflow_dispatch"]
    conc["concurrency:<br/>новая попытка в той же ветке<br/>отменяет предыдущую"]

    subgraph ci["GitHub Actions (ubuntu-latest)"]
        lint["Джоба 1. Линтер (ruff)<br/>ruff check src tests scripts<br/>ruff format --check"]
        t311["Джоба 2. Тесты, Python 3.11<br/>pytest + coverage ≥ 80%<br/>JUnit, coverage.xml и Allure"]
        publish["Джоба 5. Отправка результатов<br/>Test IT, основная ветка"]
        smoke["Джоба 3. Smoke<br/>/health = status ok<br/>главная страница содержит<br/>«Помощник судьи»"]
        docker["Джоба 4. Образ<br/>needs: lint, test, smoke"]
    end

    subgraph img["Джоба 4 по шагам"]
        b1["Сборка образа (Buildx, кэш GHA)"]
        b2["Smoke в контейнере<br/>порт 18000, /health, логи при провале"]
        b3["Скан Trivy<br/>CRITICAL/HIGH → SARIF<br/>находка → провал (exit-code 1)"]
        b4["Загрузка SARIF в Security"]
        b5["Публикация в GHCR<br/>только не для PR"]
    end

    deploy["Локальный деплой<br/>docker compose -f docker-compose.deploy.yml up -d"]
    ghcr[("GHCR: образ")]

    trig --> conc
    conc --> lint
    conc --> t311
    conc --> smoke
    lint --> docker
    t311 --> docker
    t311 -->|"отчёт pytest"| publish
    smoke --> docker
    docker --> b1 --> b2 --> b3 --> b4 --> b5
    b5 --> ghcr
    ghcr -.->|"docker pull"| deploy

    lint -.->|"ошибка"| stop["Остановка сборки образа"]
    t311 -.->|"красный"| stop
    smoke -.->|"красный"| stop
    b2 -.->|"красный"| stop
    b3 -.->|"красный"| stop
```

## Состояния прогона

```mermaid
stateDiagram-v2
    [*] --> queued: событие GitHub
    queued --> in_progress: раннер выделен
    queued --> cancelled: отменён concurrency
    in_progress --> success: все джобы зелёные
    in_progress --> failure: хотя бы одна джоба красная
    in_progress --> cancelled: новый push в ту же ветку
    success --> [*]: образ опубликован (для не-PR)
    failure --> [*]: подробности в журнале запуска
```

## Джобы и их смысл

| № | Джоба | Что проверяет | Артефакты | Блокирует образ |
| :- | :--- | :--- | :--- | :--- |
| 1 | **Линтер (ruff)** | Стиль, ошибки, импорты (I001), форматирование | — | Да |
| 2 | **Тесты (Python 3.11)** | Автотесты, покрытие ≥ 80% | `test-reports` и `allure-report` (14 дней) | Да |
| 3 | **Smoke-проверка** | Приложение запускается, `/health` и главная страница отвечают | — | Да |
| 4 | **Образ** | Сборка, запуск контейнера, уязвимости, публикация | SARIF в Security, теги в Summary | — |
| 5 | **Отправка результатов** | Передаёт отчёт pytest в Test IT после завершения проверок основной ветки | Прогон в Test IT со ссылкой на GitHub Actions | — |

Сборка образа начинается после успешного завершения проверок стиля, автоматических тестов и запуска приложения. Отправка в Test IT выполняется отдельно после завершения тестов, включая запуски с ошибками, если pytest успел записать отчёт. [Настройка отправки](../instructions/test_it.md#настройка-отправки).

## Теги образа

| Тег | Когда появляется | Зачем |
| :--- | :--- | :--- |
| `<имя ветки>` | Push в ветку | Тестовая сборка конкретной ветки |
| `pr-<номер>` | Pull request | Проверка PR (публикации нет) |
| `sha-<короткий хеш>` | Всегда | Точная привязка к коммиту |
| `X.Y.Z` и `X.Y` | Тег `vX.Y.Z` | Версии релиза (semver) |
| `latest` | Только ветка по умолчанию (`main`) | То, что скачивает локальный деплой |

## Публикация и права

- Вход в GHCR выполняется только для не-PR событий: `if: github.event_name != 'pull_request'`.
- Используется `secrets.GITHUB_TOKEN` с правами `packages: write` и `security-events: write`.
- На PR образ собирается и проверяется, но **не публикуется** — в реестр не попадает код из PR.
- Пакет GHCR должен быть **публичным**, иначе `docker pull` на ноутбуке требует `docker login`.

## Что видно в интерфейсе GitHub Actions

| Место | Что смотреть |
| :--- | :--- |
| Список прогонов | Автор события (`dependabot[bot]` — бот), ветка, статус |
| Джоба «Тесты» | Traceback pytest: имя теста, `assert`, файл и строка |
| Джоба «Линтер» | Вывод `ruff check` построчно (код правила, путь, строка) |
| Summary прогона | Теги опубликованного образа |
| Artifacts | `test-reports` содержит результаты и покрытие кода. `allure-report` содержит отчёт для браузера |
| Security → Code scanning | Находки Trivy (SARIF) |

**Важно:** логи Actions доступны только после входа в GitHub. Без авторизации видно лишь
аннотации (например, «Process completed with exit code 1»), но не сам вывод.


## Локальный деплой после зелёного пайплайна

```bat
:: один раз: файл .env рядом с docker-compose.deploy.yml
:: JUDGE_IMAGE=ghcr.io/xnairix/judge_helper/judge-helper:latest
:: APP_PORT=8000
:: APP_HTTPS_PORT=8001
deploy.cmd
```

Скрипт `deploy.cmd` определяет текущий IPv4-адрес ноутбука в сети Wi-Fi, при необходимости
перевыпускает самоподписанный сертификат и запускает
`docker compose -f docker-compose.deploy.yml up -d`. Compose скачивает свежий `latest`,
поднимает два контейнера (`app` и HTTPS-шлюз `gateway`), приложение при старте создаёт схему
и применяет миграции ранних версий. Проверка: `curl -k https://127.0.0.1:8001/health`
→ `{"status":"ok"}`. Доступ с других устройств сети — по адресу
`https://<имя-компьютера>.local:8001/` (см. [04-deployment.md](04-deployment.md),
[руководство по сетевому доступу](../instructions/доступ_по_локальной_сети_и_https.md)).

## Учебная демонстрация красного прогона

В репозитории есть ветка `demo/red-test` с намеренно падающим тестом
`app/tests/test_demo_red.py` (`assert 1 == 2`). Её прогон красный — удобно показывать
«как читать ошибку в логе». Исправление (`assert 1 == 1`, коммит, push) делает прогон зелёным.
Это тот же путь, которым в проекте были устранены три реальные причины падения CI:
отсутствие `app/tests/__init__.py`, ошибки I001 после появления пакета `tests`
и несуществующая версия `aquasecurity/trivy-action@0.28.0` (теги публикуются как `v0.36.0`).

## Связь со следующими диаграммами

- Используемые сервисы GitHub, права доступа и типовые отклонения — [10-github-integration.md](10-github-integration.md).
- Порты и размещение контейнеров — [04-deployment.md](04-deployment.md).
- Сценарий «push → образ → запуск» во времени — [05-sequences.md](05-sequences.md), сценарий 6.
