# 3. C4-компоненты: внутреннее устройство API-приложения

**Назначение диаграммы.** Раскрыть контейнер **API-приложение** на компоненты и показать,
как проходит запрос от HTTP-входа до Хранилища SQLite. Уровень C4 L3.

**Источники:** `app/src/judge_helper/` — `main.py`, `middleware.py`, `deps.py`, `security.py`,
`services.py`, `database.py`, `models.py`, `schemas.py`, `utils.py`, `routers/*.py`.

## Диаграмма

```mermaid
flowchart TB
    http["HTTP-запрос от Веб-интерфейса"]

    subgraph api["API-приложение (контейнер)"]
        mw["Middleware-конвейер<br/><i>[Component: middleware.py]</i><br/>request_id, rate limit 100/мин,<br/>RELEASE-логи без ПД"]
        static["Статика Веб-интерфейса<br/><i>[Component: static/index.html]</i><br/>маршрут /"]
        routers["Роутеры API<br/><i>[Component: routers/*.py]</i><br/>auth, users, competitions,<br/>participants, scores, results, reports"]
        schemas["Схемы валидации<br/><i>[Component: schemas.py]</i><br/>Pydantic-модели запросов/ответов"]
        deps["Зависимости<br/><i>[Component: deps.py]</i><br/>get_db, get_current_user"]
        sec["Слой безопасности<br/><i>[Component: security.py]</i><br/>PBKDF2, JWT HS256,<br/>одноразовые токены"]
        svc["Сервисный слой<br/><i>[Component: services.py]</i><br/>правила доступа, аудит,<br/>уведомления, sweep_expired"]
        utils["Утилиты<br/><i>[Component: utils.py]</i><br/>normalize_fio, mean, round2"]
        orm["ORM-модели<br/><i>[Component: models.py]</i><br/>11 таблиц"]
        dal["Слой данных<br/><i>[Component: database.py]</i><br/>engine, session_factory,<br/>create_all, run_simple_migrations"]
    end

    sqlite[("Хранилище SQLite")]

    http --> mw
    mw -->|"маршрутизация"| static
    mw -->|"маршрутизация"| routers
    routers -->|"валидация входа"| schemas
    routers -->|"current_user, db"| deps
    deps -->|"проверка JWT, отзыва,<br/>token_version"| sec
    deps -->|"SELECT users"| orm
    routers -->|"require_member, require_admin,<br/>require_status, audit, notify_*"| svc
    routers -->|"нормализация ФИО,<br/>среднее, округление"| utils
    svc --> utils
    routers --> orm
    svc --> orm
    orm --> dal
    dal -->|"SQL"| sqlite
    static -.->|"вызовы REST<br/>(из браузера)"| routers
```

## Таблица компонентов

| Компонент | Ответственность | Ключевые функции/классы | Файл |
| :--- | :--- | :--- | :--- |
| **Middleware-конвейер** | Присваивает `request_id`, ограничивает частоту запросов (100/мин с IP), пишет технические RELEASE-логи без персональных данных | `RateLimiter`, `register_middleware`, `request_id_var` | `middleware.py` |
| **Статика Веб-интерфейса** | Отдаёт единственную HTML-страницу по `/` | `StaticFiles(html=True)` | `static/index.html` |
| **Роутеры API** | 7 групп эндпоинтов: аутентификация, пользователь, соревнования, участники, оценки, результаты, отчёты | `APIRouter` в каждом файле | `routers/` |
| **Схемы валидации** | Проверяют типы, диапазоны (оценки 0..10), форматы email, ограничения длины | Pydantic-модели `ScoreIn`, `SyncIn`, `LoginIn`, … | `schemas.py` |
| **Зависимости** | Открывают сессию БД на запрос; извлекают и проверяют текущего пользователя | `get_db`, `get_current_user` | `deps.py` |
| **Слой безопасности** | Хеширование/проверка паролей (PBKDF2-HMAC-SHA256, 100 000 итераций), выпуск и проверка JWT (HS256), одноразовые токены | `hash_password`, `verify_password`, `create_access_token`, `decode_token`, `random_token` | `security.py` |
| **Сервисный слой** | Правила доступа и статусов, аудит, уведомления, регламентные операции | `require_member`, `require_admin`, `require_status`, `audit`, `notify_user`, `sweep_expired` | `services.py` |
| **Утилиты** | Нормализация ФИО для поиска дублей; среднее и округление half-to-even | `normalize_fio`, `mean`, `round2` | `utils.py` |
| **ORM-модели** | Описание 11 таблиц и ограничений уникальности | `User`, `Competition`, `Judge`, `Invite`, `Participant`, `Score`, `AuthToken`, `RevokedToken`, `Notification`, `EmailOutbox`, `AuditLog` | `models.py` |
| **Слой данных** | Создание engine и фабрики сессий, создание схемы, миграции ранних версий | `make_engine`, `make_session_factory`, `Base.metadata.create_all`, `run_simple_migrations` | `database.py` |

## Порядок обработки запроса (сквозной путь)

1. **Middleware-конвейер** присваивает `request_id`, проверяет лимит запросов.
   При превышении — сразу `429` с заголовком `X-Request-ID`, дальше запрос не идёт.
2. **Роутер** принимает запрос и валидирует тело через **Схемы валидации** (например, оценка
   вне 0..10 отклоняется с `422` ещё до бизнес-логики).
3. **Зависимости** достают пользователя: проверяются подпись JWT, тип токена (`access`),
   срок, отзыв `jti` и совпадение `token_version` (сброс пароля завершает сессии).
4. **Сервисный слой** проверяет права и статус: чужаку — `404` (защита от IDOR),
   не администратору — `403`, действие не в том статусе — `403`/`409`.
5. **Роутер** выполняет бизнес-операцию через **ORM-модели**, при необходимости вызывает
   **Утилиты** (нормализация ФИО, среднее, округление).
6. **Сервисный слой** пишет запись в аудит-лог и создаёт уведомления (в БД).
7. **Слой данных** фиксирует транзакцию в **Хранилище SQLite**.
8. Middleware добавляет `X-Request-ID` и пишет строку RELEASE-лога: путь, метод, статус,
   длительность — без email, ФИО, оценок и токенов.

## Особенности реализации, важные для чтения диаграмм

1. **Rate limiter и блокировка входа живут в памяти процесса** (`app.state.rate_limiter`,
   `app.state.login_throttler`). При нескольких репликах приложения лимиты считались бы
   отдельно в каждой — для учебной однопроцессной поставки это допустимо.
2. **Блокировка входа** — отдельный механизм от общего rate limit: 5 неудачных попыток
   за 15 минут по паре «email + IP» (проверяется в роутере `auth`).
3. **Регламентные операции вызываются лениво**: `sweep_expired` выполняется при запросе списка
   соревнований, а не отдельным планировщиком. Так автоудаление через год и очистка аудита
   работают без фоновых процессов.
4. **Аудит — отдельная таблица, а не лог-файл**: записи содержат `request_id`, IP, user-agent,
   старое и новое значение в JSON, а для офлайн-конфликтов — флаг `conflict_overwritten`.
5. **Отчёты (CSV/PNG/PDF) — компонент роутера `reports`**, а не отдельный сервис: генерация
   выполняется синхронно в процессе API-приложения.

## Связь со следующими диаграммами

- Сценарии вызовов во времени — [05-sequences.md](05-sequences.md).
- Потоки данных и границы доверия — [06-data-flows.md](06-data-flows.md).
- Таблицы и связи — [07-data-model.md](07-data-model.md).
- Состояния сущностей — [08-state-machines.md](08-state-machines.md).
