# 7. ER-модель данных

**Назначение.** Описать таблицы, ключи, связи и ограничения целостности так, как они
реализованы в ORM. Модель соответствует файлу `app/src/judge_helper/models.py`
(11 таблиц) и настройкам SQLAlchemy в `database.py`.

## Диаграмма «сущность — связь»

```mermaid
erDiagram
    USERS {
        int id PK
        string email UK "уникальный, индекс"
        string full_name
        string password_hash "PBKDF2 + соль"
        bool email_confirmed
        int token_version "сброс пароля ++"
        bool notifications_enabled
        bool email_notifications_enabled
        datetime created_at
    }

    COMPETITIONS {
        int id PK
        string name
        string place
        string dates "свободный текст ДД.ММ.ГГГГ"
        string status "planned | started | finished"
        int admin_id FK
        bool deleted "soft-delete"
        datetime deleted_at
        datetime finished_at
        datetime created_at
    }

    JUDGES {
        int id PK
        int competition_id FK
        int user_id FK
        datetime added_at
    }

    INVITES {
        int id PK
        int competition_id FK
        string email "индекс"
        string status "pending | accepted | declined | expired"
        datetime created_at
        datetime expires_at "7 дней"
    }

    PARTICIPANTS {
        int id PK
        int competition_id FK
        string last_name
        string first_name
        string patronymic
        string category "Дети | Юниоры | Взрослые | Ветераны"
        text comment
        string normalized_fio "для поиска дублей"
    }

    SCORES {
        int id PK
        int competition_id FK
        int judge_id FK
        int participant_id FK
        int artistry "0..10 (валидация схемой)"
        int technique "0..10 (валидация схемой)"
        text comment
        datetime client_time "время клиента для LWW"
        datetime server_received_at
        datetime updated_at
    }

    AUTH_TOKENS {
        int id PK
        int user_id FK
        string type "confirm | reset"
        string token UK
        datetime expires_at "24 часа"
        bool used
        datetime created_at
    }

    REVOKED_TOKENS {
        int id PK
        string jti UK
        datetime expires_at
    }

    NOTIFICATIONS {
        int id PK
        int user_id FK
        string kind "invited | started | finished | ..."
        text text
        bool read
        datetime created_at
    }

    EMAIL_OUTBOX {
        int id PK
        string to_email "индекс"
        string subject
        text body
        datetime created_at
    }

    AUDIT_LOG {
        int id PK
        datetime ts "индекс"
        int user_id "логическая ссылка"
        string role "admin | judge | system"
        string action
        string entity_type
        string entity_id
        text old_value "JSON"
        text new_value "JSON"
        bool conflict_overwritten
        string ip
        string user_agent
        string request_id
    }

    USERS ||--o{ COMPETITIONS : "admin_id"
    USERS ||--o{ JUDGES : "user_id"
    COMPETITIONS ||--o{ JUDGES : "competition_id"
    COMPETITIONS ||--o{ INVITES : "competition_id"
    COMPETITIONS ||--o{ PARTICIPANTS : "competition_id"
    COMPETITIONS ||--o{ SCORES : "competition_id"
    USERS ||--o{ SCORES : "judge_id"
    PARTICIPANTS ||--o{ SCORES : "participant_id"
    USERS ||--o{ AUTH_TOKENS : "user_id"
    USERS ||--o{ NOTIFICATIONS : "user_id"
    USERS ||--o{ AUDIT_LOG : "user_id (логическая)"
```

## Назначение таблиц

| Таблица | Назначение | Ключевые правила |
| :--- | :--- | :--- |
| `users` | Судьи (все пользователи системы) | Email уникален; пароль только в виде хеша; `token_version` завершает сессии |
| `competitions` | Соревнования | `status` — строка из трёх значений; `deleted` — мягкое удаление; `admin_id` — создатель |
| `judges` | Связь «судья ↔ соревнование» | Пара `(competition_id, user_id)` уникальна |
| `invites` | Приглашения по email | Статус `pending` до принятия/отклонения/истечения; срок 7 дней |
| `participants` | Участники соревнования | Пара `(competition_id, normalized_fio)` уникальна — защита от дублей ФИО |
| `scores` | Оценки судьи участнику | Тройка `(competition_id, judge_id, participant_id)` уникальна; хранится клиентское время для LWW |
| `auth_tokens` | Одноразовые токены подтверждения email и сброса пароля | Токен уникален; `used` исключает повторное использование; срок 24 часа |
| `revoked_tokens` | Отозванные JWT при выходе | Проверка по `jti` при каждом запросе |
| `notifications` | Внутренние уведомления | Учитывают настройки пользователя |
| `email_outbox` | Имитация отправленных писем | Внешний SMTP не используется |
| `audit_log` | Аудит действий | JSON old/new, `request_id`, флаг конфликта; хранится 180 дней |

## Ограничения целостности

| Ограничение | Где объявлено | Что защищает |
| :--- | :--- | :--- |
| `users.email` UNIQUE | `models.py` | Один аккаунт на email |
| `uq_judge_pair (competition_id, user_id)` | `models.py` | Нельзя дважды добавить судью в соревнование |
| `uq_participant_fio (competition_id, normalized_fio)` | `models.py` | Дубли ФИО в одном соревновании невозможны даже при разном регистре и лишних пробелах |
| `uq_score_trio (competition_id, judge_id, participant_id)` | `models.py` | Повторная оценка — обновление, а не дубль (основа LWW) |
| `auth_tokens.token` UNIQUE, `revoked_tokens.jti` UNIQUE | `models.py` | Одноразовость и однозначность токенов |

**Важное уточнение про оценки 0..10.** В базе колонки `artistry` и `technique` — обычные
`Integer` без `CHECK`-ограничения. Диапазон проверяется **на уровне схемы запроса**
(Pydantic, `schemas.py`), поэтому при обходе API (прямой доступ к БД) ограничение не действует.
Это осознанное решение для учебной поставки; в продуктиве диапазон дублируют `CHECK`-ограничением.

## Особенности модели, заметные при чтении

1. **`audit_log.user_id` — логическая ссылка**, а не внешний ключ: запись аудита должна
   сохраняться даже после удаления пользователя. Поэтому FK не объявлен.
2. **Статусы хранятся строками**, а не SQL-ENUM: `competitions.status`
   (`planned`/`started`/`finished`), `invites.status`, `auth_tokens.type`, `notifications.kind`.
   Значения перечислений заданы в Python (`CompetitionStatus`, `Category`).
3. **Категория участника хранится по-русски** (`Дети`, `Юниоры`, `Взрослые`, `Ветераны`) —
   это значения `Category`, они попадают в отчёты и фильтры как есть.
4. **Даты соревнования — свободный текст** (`dates: String(200)`): ТЗ допускает одиночную дату,
   диапазон или перечисление дат в формате ДД.ММ.ГГГГ. Поэтому это не `DATE`, а строка.
5. **Все временные метки — «наивный UTC»**: SQLite не хранит часовой пояс, поэтому `utcnow()`
   возвращает UTC без `tzinfo`. При вычислениях это надо учитывать (известный дефект DEF-04
   про смещение дат в CSV связан именно с этим ограничением).
6. **Удаление соревнования — мягкое**: строка остаётся, `deleted = true`, API отвечает `404`.
   Это сохраняет аудит и историю; физического удаления нет (кроме очистки аудита и токенов).

## Связь со следующими диаграммами

- Переходы `competitions.status` и `invites.status` — [08-state-machines.md](08-state-machines.md).
- Какие процессы пишут в таблицы — [06-data-flows.md](06-data-flows.md).
- Проверки прав перед чтением/записью — [03-c4-components.md](03-c4-components.md).
