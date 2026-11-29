# 8. Диаграммы состояний критичных сущностей

**Назначение.** Зафиксировать допустимые состояния и переходы для сущностей, где ошибка
в состоянии приводит к нарушению требований: соревнование, приглашение, одноразовый токен,
учётная запись, элемент офлайн-синхронизации.

**Источники:** `routers/competitions.py` (`start_competition`, `finish_competition`,
`delete_competition`, обработчики приглашений), `routers/auth.py`, `routers/scores.py`,
`services.py` (`require_status`, `sweep_expired`), `settings.py` (сроки).

---

## 8.1. Соревнование (`competitions.status`)

```mermaid
stateDiagram-v2
    [*] --> planned: POST /competitions<br/>(создатель становится администратором и судьёй)
    planned --> started: POST /start<br/>[администратор]<br/>pending-приглашения → expired,<br/>уведомление судьям, аудит
    started --> finished: POST /finish<br/>[администратор, все участники оценены]<br/>finished_at = сейчас, уведомление, аудит
    planned --> deleted: DELETE<br/>[администратор, до старта]
    finished --> deleted: DELETE<br/>[администратор, после завершения]
    finished --> deleted: sweep_expired<br/>[через 365 дней, автоматически,<br/>без уведомлений]
    deleted --> [*]

    planned --> planned: POST /finish → 409<br/>«соревнование не начато»
    started --> started: POST /start → 409<br/>«уже начато»
    started --> started: DELETE → 409<br/>«удаление после старта запрещено»
    deleted --> deleted: любой запрос → 404
```

### Таблица переходов

| Из | Событие | Условие | Результат |
| :--- | :--- | :--- | :--- |
| — | `POST /competitions` | Пользователь авторизован | `planned`, создаётся запись в `judges` |
| `planned` | `POST /start` | Запрашивает администратор | `started`, все `pending`-приглашения → `expired` |
| `planned` | `POST /finish` | — | `409` (нельзя завершить неначатое) |
| `started` | `POST /finish` | Все участники имеют хотя бы одну оценку | `finished`, `finished_at`, предупреждения по неполным оценкам судей |
| `started` | `POST /finish` | Есть участники без оценок | `409` + список ФИО (состояние не меняется) |
| `started` | `DELETE` | — | `409` (запрещено ТЗ) |
| `planned`, `finished` | `DELETE` | Запрашивает администратор | `deleted = true`, `deleted_at`, аудит; API отдаёт `404` |
| `finished` | `sweep_expired` | Прошло 365 дней с `finished_at` | `deleted = true` без уведомлений |

---

## 8.2. Приглашение (`invites.status`)

```mermaid
stateDiagram-v2
    [*] --> pending: POST /invites<br/>[администратор, status = planned]<br/>срок 7 дней
    pending --> accepted: POST /accept<br/>[приглашённый, до старта]<br/>создаётся запись в judges
    pending --> declined: POST /decline<br/>[приглашённый, до старта]
    pending --> expired: POST /start<br/>[массово при старте соревнования]
    pending --> expired: истёк срок 7 дней
    accepted --> [*]
    declined --> [*]
    expired --> [*]

    pending --> pending: accept/decline после старта → 403/409<br/>(приглашение недоступно)
    expired --> expired: accept → 403/409
```

### Таблица переходов

| Из | Событие | Условие | Результат |
| :--- | :--- | :--- | :--- |
| — | `POST /invites` | Администратор, соревнование `planned`, email ещё не приглашён | `pending`, `expires_at = сейчас + 7 дней`, письмо-имитация |
| `pending` | `POST /accept` | Соревнование `planned` | `accepted`, пользователь добавлен в `judges`, уведомление администратору |
| `pending` | `POST /decline` | Соревнование `planned` | `declined` |
| `pending` | `POST /start` | — | Все `pending` → `expired` (правило ТЗ 3.1) |
| `pending` | Истечение срока | `expires_at` в прошлом | `expired` (проверяется при обращении) |
| `pending` | `accept`/`decline` после старта | — | Ошибка: принятие и отклонение недоступны |

---

## 8.3. Одноразовый токен (`auth_tokens`)

```mermaid
stateDiagram-v2
    [*] --> issued: регистрация (type = confirm)<br/>или запрос сброса (type = reset)
    issued --> used: POST /confirm-email<br/>или POST /reset-password
    issued --> expired: прошло 24 часа
    used --> [*]: запись удаляется sweep_expired
    expired --> [*]: запись удаляется sweep_expired

    used --> used: повторное использование → ошибка<br/>«токен уже использован»
    expired --> expired: использование → ошибка<br/>«токен истёк»
```

| Свойство | Значение |
| :--- | :--- |
| Срок жизни | 24 часа (`RESET_TTL_HOURS`) |
| Одноразовость | Флаг `used = true` после применения |
| Назначение | `confirm` — подтверждение email; `reset` — сброс пароля |
| Очистка | `sweep_expired`: удаляются использованные и истёкшие |

---

## 8.4. Учётная запись и сессии (`users`)

```mermaid
stateDiagram-v2
    [*] --> unconfirmed: POST /register<br/>email_confirmed = false
    unconfirmed --> confirmed: POST /confirm-email<br/>[валидный токен confirm]
    confirmed --> confirmed: POST /login<br/>[верный пароль]<br/>выпуск access + refresh
    confirmed --> confirmed: POST /logout<br/>jti → revoked_tokens
    confirmed --> confirmed: POST /reset-password<br/>token_version++<br/>все старые JWT недействительны
    confirmed --> confirmed: POST /refresh<br/>[валидный refresh]
    unconfirmed --> unconfirmed: POST /login → 403<br/>«подтвердите email»

    note right of confirmed
        Проверка каждого запроса:
        подпись JWT, type = access,
        срок, отсутствие jti в revoked_tokens,
        совпадение token_version
    end note
```

| Переход | Что меняется | Что происходит со старыми сессиями |
| :--- | :--- | :--- |
| Регистрация | Создаётся пользователь, `email_confirmed = false` | Сессий ещё нет |
| Подтверждение email | `email_confirmed = true`, токен `used` | — |
| Вход | Выпускаются access (8 ч) и refresh (30 дней) | — |
| Выход | `jti` access-токена попадает в `revoked_tokens` | Текущий токен недействителен |
| Сброс пароля | `token_version` увеличивается, пароль заменяется | **Все** ранее выпущенные токены недействительны |
| Блокировка входа | 5 неудач за 15 минут по email+IP | Временная блокировка в памяти процесса |

---

## 8.5. Элемент офлайн-синхронизации оценки

```mermaid
stateDiagram-v2
    [*] --> received: элемент очереди в POST /scores/sync
    received --> applied_new: оценки ещё нет<br/>INSERT, аудит create
    received --> applied_update: client_time ≥ сохранённого<br/>UPDATE, уведомление score_overwritten
    received --> skipped_older: client_time < сохранённого<br/>аудит conflict_overwritten = true
    applied_new --> [*]: ответ applied = true, reason = applied
    applied_update --> [*]: ответ applied = true, reason = applied
    skipped_older --> [*]: ответ applied = false, reason = older
```

| Состояние | Условие | Запись в БД | Ответ клиенту |
| :--- | :--- | :--- | :--- |
| `applied_new` | Записи нет | Новая строка `scores` | `applied: true`, `reason: applied` |
| `applied_update` | Входящее время ≥ сохранённого | Обновление значений и `client_time` | `applied: true`, `reason: applied` |
| `skipped_older` | Входящее время старее | Только запись в `audit_log` (конфликт) | `applied: false`, `reason: older` |

**Почему так.** Правило LWW (last-write-wins) выбрано в ТЗ для офлайн-режима: судья может
работать без сети, а при восстановлении связи его очередь «догоняет» сервер. Проигравшая запись
не удаляется бесследно — она сохраняется в аудите, чтобы конфликт можно было разобрать.

---

## Связь со следующими диаграммами

- Сами сценарии с сообщениями — [05-sequences.md](05-sequences.md).
- Поля и ограничения таблиц — [07-data-model.md](07-data-model.md).
- Состояния прогона CI (queued → success/failure) — [09-cicd.md](09-cicd.md).
