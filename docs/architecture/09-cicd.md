# 9. Схема CI/CD

**Назначение.** Показать полный путь изменения кода: от `git push` до работающего контейнера
на ноутбуке. Схема отражает фактический workflow `.github/workflows/ci.yml` (GitHub Actions)
и альтернативный `.gitlab-ci.yml`.

## Общая схема пайплайна

```mermaid
flowchart TB
    trig["События запуска<br/>push в любую ветку<br/>pull_request<br/>тег v*<br/>workflow_dispatch"]
    conc["concurrency:<br/>новая попытка в той же ветке<br/>отменяет предыдущую"]

    subgraph ci["GitHub Actions (ubuntu-latest)"]
        lint["Джоба 1. Линтер (ruff)<br/>ruff check src tests scripts<br/>ruff format --check"]
        t311["Джоба 2a. Тесты, Python 3.11<br/>pytest + coverage ≥ 80%<br/>junit + coverage.xml"]
        t312["Джоба 2b. Тесты, Python 3.12<br/>тот же набор, fail-fast: false"]
        smoke["Джоба 3. Smoke<br/>/health = status ok<br/>главная страница содержит<br/>«Помощник судьи»"]
        docker["Джоба 4. Образ<br/>needs: lint, test, smoke"]
    end

    subgraph img["Джоба 4 по шагам"]
        b1["Сборка образа (Buildx, кэш GHA)"]
        b2["Smoke в контейнере<br/>порт 18000, /health, логи при провале"]
        b3["Скан Trivy<br/>CRITICAL/HIGH → SARIF"]
        b4["Загрузка SARIF в Security"]
        b5["Публикация в GHCR<br/>только не для PR"]
    end

    deploy["Локальный деплой<br/>docker compose -f docker-compose.deploy.yml up -d"]
    ghcr[("GHCR: образ")]

    trig --> conc
    conc --> lint
    conc --> t311
    conc --> t312
    conc --> smoke
    lint --> docker
    t311 --> docker
    t312 --> docker
    smoke --> docker
    docker --> b1 --> b2 --> b3 --> b4 --> b5
    b5 --> ghcr
    ghcr -.->|"docker pull"| deploy

    lint -.->|"красный"| stop["Остановка: последующие джобы skipped"]
    t311 -.->|"красный"| stop
    t312 -.->|"красный"| stop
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
    failure --> [*]: образ не собирается / не публикуется
```

## Джобы и их смысл

| № | Джоба | Что проверяет | Артефакты | Блокирует образ |
| :- | :--- | :--- | :--- | :--- |
| 1 | **Линтер (ruff)** | Стиль, ошибки, импорты (I001), форматирование | — | Да |
| 2 | **Тесты (Python 3.11 и 3.12)** | 211 автотестов, покрытие ≥ 80%, совместимость версий | `test-reports`: `coverage.xml`, `report.xml` (14 дней) | Да |
| 3 | **Smoke-проверка** | Приложение запускается, `/health` и главная страница отвечают | — | Да |
| 4 | **Образ** | Сборка, запуск контейнера, уязвимости, публикация | SARIF в Security, теги в Summary | — |

**Принцип fail-fast.** Джоба «Образ» объявляет `needs: [lint, test, smoke]`. Если любая из трёх
предыдущих красная, четвёртая даже не запускается (в интерфейсе — `skipped`). Это дешевле, чем
собирать образ из заведомо непроверенного кода.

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
| Artifacts | `test-reports` — скачиваемые coverage/junit |
| Security → Code scanning | Находки Trivy (SARIF) |

**Важно:** логи Actions доступны только после входа в GitHub. Без авторизации видно лишь
аннотации (например, «Process completed with exit code 1»), но не сам вывод.

## Альтернативный пайплайн GitLab CI

```mermaid
flowchart LR
    push["git push в GitLab"] --> stage["stage: test<br/>image: python:3.11"]
    stage --> deps["pip install -r app/requirements-dev.txt"]
    deps --> tests["pytest --cov --cov-fail-under=80<br/>--junitxml=report.xml"]
    tests --> art["Артефакты:<br/>coverage.xml, junit report"]
    tests -.->|"покрытие из вывода"| cov["coverage: /TOTAL.* (\\d+)%/"]
```

GitLab-вариант содержит только тестовую стадию: он демонстрирует переносимость проверок,
но полный цикл сборки и публикации реализован в GitHub Actions.

## Локальный деплой после зелёного пайплайна

```bat
:: один раз: файл .env рядом с docker-compose.deploy.yml
:: JUDGE_IMAGE=ghcr.io/xnairix/judge_helper/judge-helper:latest
:: APP_PORT=8300
docker compose -f docker-compose.deploy.yml up -d
```

Compose скачивает свежий `latest`, поднимает контейнер, приложение при старте создаёт схему
и применяет миграции ранних версий. Проверка: `GET /health` → `{"status":"ok"}`.

## Учебная демонстрация красного прогона

В репозитории есть ветка `demo/red-test` с намеренно падающим тестом
`app/tests/test_demo_red.py` (`assert 1 == 2`). Её прогон красный — удобно показывать
«как читать ошибку в логе». Исправление (`assert 1 == 1`, коммит, push) делает прогон зелёным.
Это тот же путь, которым в проекте были устранены три реальные причины падения CI:
отсутствие `app/tests/__init__.py`, ошибки I001 после появления пакета `tests`
и несуществующая версия `aquasecurity/trivy-action@0.28.0` (теги публикуются как `v0.36.0`).

## Связь со следующими диаграммами

- Сетевые детали push, DNS, TLS и матрица ошибок доступа — [10-github-integration.md](10-github-integration.md).
- Порты и размещение контейнеров — [04-deployment.md](04-deployment.md).
- Сценарий «push → образ → запуск» во времени — [05-sequences.md](05-sequences.md), сценарий 6.
