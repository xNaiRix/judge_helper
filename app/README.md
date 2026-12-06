# Помощник судьи — приложение

Браузерный интерфейс находится в `src/judge_helper/static/`, сервер на Python и FastAPI — в `src/judge_helper/`, автотесты — в `tests/`. Состояние текущей сборки видно в [GitHub Actions](https://github.com/xNaiRix/judge_helper/actions/workflows/ci.yml).

## Быстрый старт

Выполните команды из корня проекта в PowerShell с Python 3.11 или новее.

```powershell
Set-Location app
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn judge_helper.asgi:app --reload --app-dir src
```

На Linux и macOS используйте `.venv/bin/python` вместо `.\.venv\Scripts\python.exe`. Откройте [приложение](http://127.0.0.1:8000/) или [интерактивное описание программного интерфейса](http://127.0.0.1:8000/docs).

## Docker

В каталоге `app` выполните `docker compose up --build`. Приложение откроется по адресу `http://127.0.0.1:8000/`, данные сохранятся в томе `judge_data`. Для запуска готового образа и доступа с других устройств используйте [инструкцию по сетевому стенду](../docs/development/instructions/доступ_по_локальной_сети_и_https.md).

В рабочем окружении задайте `APP_ENV=production` и `APP_SECRET_KEY` длиной не менее 32 символов. Секрет можно создать командой `python -c "import secrets; print(secrets.token_urlsafe(48))"`. В рабочем окружении режим `ECHO_EMAIL_TOKENS=1` запрещён. Остальные параметры перечислены в [технической документации](../docs/development/architecture/документация_приложения.md#5-конфигурация-env).

## Тесты

Выполните команды из каталога `app` в виртуальном окружении с установленными зависимостями.

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pytest --cov=judge_helper --cov-report=term-missing
```

Для демонстрационного прогона на отдельном тестовом сервере выполните `.\.venv\Scripts\python.exe scripts/e2e_demo.py http://127.0.0.1:8000`. Для этого прогона включите `ECHO_EMAIL_TOKENS=1` до запуска сервера, чтобы код подтверждения был доступен в ответе сервера.

- [Руководство пользователя](../docs/development/user-flow/руководство_пользователя.md)
- [Проверки и публикация сборки](../docs/development/architecture/09-cicd.md)
