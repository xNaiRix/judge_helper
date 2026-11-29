# 5. Диаграммы последовательности: ключевые сценарии

**Назначение.** Показать во времени, как участники и компоненты обмениваются сообщениями
в пяти ключевых сценариях. Имена участников совпадают с глоссарием
[README.md](README.md#единый-глоссарий-одинаковые-имена-во-всех-схемах).

**Источники:** `routers/auth.py`, `routers/competitions.py`, `routers/scores.py`,
`routers/results.py`, `routers/reports.py`, `deps.py`, `services.py`, `middleware.py`.

---

## Сценарий 1. Регистрация, подтверждение email и вход

```mermaid
sequenceDiagram
    autonumber
    actor J as Судья
    participant UI as Веб-интерфейс
    participant MW as Middleware-конвейер
    participant R as Роутер auth
    participant SEC as Слой безопасности
    participant SVC as Сервисный слой
    participant DB as Хранилище SQLite

    J->>UI: email, ФИО, пароль, подтверждение 18+
    UI->>MW: POST /auth/register
    MW->>MW: request_id, проверка rate limit
    MW->>R: запрос
    R->>SEC: hash_password (PBKDF2, соль)
    R->>DB: INSERT users (email_confirmed = false)
    R->>DB: INSERT auth_tokens (type=confirm, срок 24 ч)
    R->>SVC: send_email → INSERT email_outbox (имитация письма)
    R-->>UI: 201 + токен подтверждения (демо-режим ECHO_EMAIL_TOKENS=1)
    UI-->>J: «Подтвердите email»

    J->>UI: токен из письма
    UI->>R: POST /auth/confirm-email
    R->>DB: UPDATE auth_tokens (used = true), users.email_confirmed = true
    R-->>UI: 200 OK

    J->>UI: email и пароль
    UI->>MW: POST /auth/login
    MW->>R: запрос
    R->>R: блокировка: 5 неудач за 15 мин по email+IP
    R->>DB: SELECT users
    R->>SEC: verify_password
    alt пароль неверный
        R->>R: register_failure
        R-->>UI: 401 «Неверный email или пароль»
    else пароль верный
        R->>SEC: create_access_token (8 ч) + create_refresh_token (30 дней)
        R->>SVC: audit (вход)
        R-->>UI: access + refresh токены
        UI-->>J: вход выполнен
    end
```

**Правила, которые видно на диаграмме:** пароль никогда не хранится в открытом виде;
подтверждение email обязательно для входа; демо-режим возвращает токен в ответе (в реальной
поставке он уходил бы письмом); неудачные попытки ограничены.

---

## Сценарий 2. Создание соревнования, приглашение и принятие приглашения

```mermaid
sequenceDiagram
    autonumber
    actor A as Администратор соревнования
    actor J as Приглашённый судья
    participant API as API-приложение
    participant SVC as Сервисный слой
    participant DB as Хранилище SQLite

    A->>API: POST /competitions (название, место, даты)
    API->>DB: INSERT competitions (status = planned, admin_id = A)
    API->>DB: INSERT judges (A — судья и администратор)
    API-->>A: 201 соревнование

    A->>API: POST /competitions/{id}/invites (email судьи)
    API->>SVC: require_admin + require_status(planned)
    SVC-->>API: проверки пройдены
    API->>DB: INSERT invites (status = pending, срок 7 дней)
    API->>SVC: notify_user / send_email
    API-->>A: 201 приглашение

    J->>API: GET /users/invitations
    API-->>J: список приглашений

    alt приглашение принято до старта
        J->>API: POST /competitions/{id}/invites/{invite_id}/accept
        API->>DB: UPDATE invites.status = accepted
        API->>DB: INSERT judges (J — судья соревнования)
        API->>SVC: уведомление администратору
        API-->>J: 200 «приглашение принято»
    else приглашение отклонено
        J->>API: POST .../decline
        API->>DB: UPDATE invites.status = declined
        API-->>J: 200
    end

    Note over API,DB: После старта все pending-приглашения<br/>переводятся в expired и принять их нельзя (ТЗ 3.1)
```

---

## Сценарий 3. Старт, выставление оценок и завершение соревнования

```mermaid
sequenceDiagram
    autonumber
    actor A as Администратор соревнования
    actor J as Судья
    participant API as API-приложение
    participant SVC as Сервисный слой
    participant DB as Хранилище SQLite

    A->>API: POST /competitions/{id}/start
    API->>SVC: require_admin + require_status(planned)
    API->>DB: UPDATE competitions.status = started
    API->>DB: UPDATE invites (pending → expired)
    API->>SVC: notify_all_judges («началось»)
    API->>SVC: audit (action = start)
    API-->>A: 200 статус started

    loop по каждому участнику
        J->>API: PUT /competitions/{id}/scores/participants/{pid}
        API->>SVC: require_member + require_status(started)
        API->>DB: UPSERT scores (judge_id, participant_id)
        API->>SVC: audit (create/update)
        API-->>J: 200 оценка (артистичность, техника, итог)
    end

    A->>API: POST /competitions/{id}/finish
    API->>SVC: require_admin + require_status(started)
    API->>DB: SELECT участники и их оценки
    alt есть участники без оценок
        API-->>A: 409 «Завершение невозможно» + список ФИО
    else все оценены
        API->>SVC: предупреждения по судьям,<br/>оценившим не всех (не блокируют)
        API->>DB: UPDATE status = finished, finished_at = сейчас
        API->>SVC: notify_all_judges («завершено»)
        API->>SVC: audit (action = finish)
        API-->>A: 200 статус finished + warnings
    end
```

---

## Сценарий 4. Офлайн-синхронизация оценок (LWW)

```mermaid
sequenceDiagram
    autonumber
    actor J as Судья
    participant UI as Веб-интерфейс
    participant API as Роутер scores
    participant SVC as Сервисный слой
    participant DB as Хранилище SQLite

    Note over J,UI: Сеть пропала — оценки копятся<br/>в локальной очереди с client_time
    J->>UI: оценки за период офлайн
    UI->>API: POST /competitions/{id}/scores/sync (items[])
    API->>SVC: require_member + require_status(started)

    loop по каждому элементу очереди
        API->>DB: SELECT scores (judge_id, participant_id)
        alt оценки ещё нет
            API->>DB: INSERT scores
            API->>SVC: audit (create)
            API-->>API: applied = true, reason = applied
        else входящее client_time >= сохранённого
            API->>DB: UPDATE scores (значения, client_time, server_received_at)
            API->>SVC: notify_user («оценка обновлена с другого устройства»)
            API->>SVC: audit (update)
            API-->>API: applied = true, reason = applied
        else входящее client_time старее
            API->>SVC: audit (conflict, conflict_overwritten = true)
            API-->>API: applied = false, reason = older
        end
    end

    API->>DB: COMMIT одной транзакцией
    API-->>UI: SyncOut { applied, skipped, results[] }
    UI-->>J: «синхронизировано N, пропущено M»
```

**Правило LWW:** побеждает запись с более поздним клиентским временем; при равенстве —
позже принятая сервером. Проигравшая запись не теряется: она сохраняется в аудит-логе
с пометкой конфликта. Дублей не возникает из-за уникального ограничения
`(competition_id, judge_id, participant_id)`.

---

## Сценарий 5. Результаты и отчёты после завершения

```mermaid
sequenceDiagram
    autonumber
    actor J as Судья
    actor A as Администратор соревнования
    participant API as API-приложение
    participant SVC as Сервисный слой
    participant UT as Утилиты
    participant DB as Хранилище SQLite

    J->>API: GET /competitions/{id}/results?sort_by=...&order=...
    API->>SVC: require_member + проверка status = finished
    API->>DB: SELECT participants, scores
    loop по каждому участнику
        API->>UT: mean(артистичность), mean(техника), mean(сумма)
        API->>UT: round2 (half-to-even, 2 знака)
        Note right of UT: Нет оценок → null, а не 0
    end
    alt запрашивает администратор
        API->>DB: SELECT судей и их оценки
        API-->>A: результаты + разбивка по судьям
    else запрашивает судья
        API-->>J: результаты без разбивки по судьям
    end

    A->>API: GET /competitions/{id}/judges/stats
    API->>DB: агрегаты по судьям
    API-->>A: статистика (только администратор)

    J->>API: GET /competitions/{id}/reports/chart.csv | chart.png | protocol.pdf
    API->>DB: SELECT итоговые показатели
    API->>UT: mean + round2
    API-->>J: файл CSV / PNG / PDF
```

**Правила, которые видно на диаграмме:** результаты и отчёты доступны только после завершения
(`409` иначе); участники без оценок не превращаются в нули; округление — «банковское»
(half-to-even), поэтому 2.5 и 3.5 округляются по-разному в зависимости от чётности;
разбивка «судья → оценка» доступна только администратору.

---

## Сценарий 6. Изменение кода → CI → образ → локальный запуск

```mermaid
sequenceDiagram
    autonumber
    actor D as Разработчик команды
    participant GH as GitHub
    participant CI as GitHub Actions
    participant REG as GHCR
    participant DC as Docker Compose (ноутбук)
    participant APP as API-приложение

    D->>GH: git push (ветка main или demo/*)
    GH->>CI: событие push запускает workflow
    CI->>CI: линтер (ruff check + format)
    par матрица тестов
        CI->>CI: pytest, Python 3.11 (coverage ≥ 80%)
    and
        CI->>CI: pytest, Python 3.12 (coverage ≥ 80%)
    end
    CI->>CI: smoke: /health и главная страница
    alt любая проверка красная
        CI-->>GH: прогон failure, образ не собирается
        D->>CI: читает traceback в логе, исправляет, push снова
    else все проверки зелёные
        CI->>CI: сборка образа + smoke в контейнере
        CI->>CI: скан Trivy (CRITICAL/HIGH)
        CI->>REG: docker push (теги: ветка, sha-*, latest)
        D->>DC: deploy.cmd (проверка IPv4, сертификат, compose up -d)
        DC->>REG: docker pull (pull_policy: always)
        DC->>APP: запуск контейнера приложения
        DC->>GW: запуск HTTPS-шлюза (Caddy, сертификат из volume certs)
        APP->>APP: create_all + run_simple_migrations
        APP-->>GW: HTTP внутри сети Docker
        GW-->>D: HTTPS /health = {"status":"ok"}
    end
```

**Смысл сценария:** локально запускается ровно тот артефакт, который прошёл все проверки.
Если пайплайн красный, до реестра и до ноутбука изменение не доходит.

---

## Связь со следующими диаграммами

- Подробная схема пайплайна и его джоб — [09-cicd.md](09-cicd.md).
- Сетевые детали push, DNS, TLS и ошибки доступа — [10-github-integration.md](10-github-integration.md).
- Состояния соревнования, приглашения и токенов — [08-state-machines.md](08-state-machines.md).
