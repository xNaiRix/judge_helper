# 10. Взаимодействие с GitHub: DNS, HTTPS, push и обработка ошибок доступа

**Назначение.** Объяснить, что именно происходит при `git push`, как разрешается имя GitHub,
как устанавливается защищённое соединение, как публикуется и скачивается образ, и что делать
при типовых ошибках сети и доступа. Материал основан на реальных ситуациях, возникших при
работе с репозиторием `xNaiRix/judge_helper`.

## 10.1. Последовательность `git push` → CI → образ → запуск

```mermaid
sequenceDiagram
    autonumber
    actor D as Разработчик
    participant GIT as Git-клиент
    participant DNS as DNS-резолвер
    participant GH as GitHub (HTTPS)
    participant CI as GitHub Actions
    participant REG as GHCR
    participant DC as Docker Compose (ноутбук)

    D->>GIT: git push origin main
    GIT->>DNS: запрос A-записи github.com
    alt DNS отвечает
        DNS-->>GIT: IP-адрес (например, 140.82.121.3)
    else DNS не отвечает (таймаут)
        GIT-->>D: Could not resolve host: github.com
        Note over D,DNS: Диагностика: Resolve-DnsName / nslookup,<br/>проверка DNS-over-HTTPS, смена DNS или сети
    end

    GIT->>GH: TCP 443 → TLS handshake (SNI = github.com)
    GH-->>GIT: сертификат, проверка цепочки и имени
    alt сертификат не прошёл проверку
        GIT-->>D: SSL certificate problem
        Note over D,GH: Проверить часы, прокси, корпоративный CA.<br/>Отключать проверку — только для разовой диагностики
    end

    GIT->>GH: GET /info/refs?service=git-receive-pack<br/>Authorization: Basic (логин + токен)
    alt 401/403
        GH-->>GIT: доступ запрещён
        Note over GIT,GH: Проверить PAT (scope repo), SSO,<br/>права на ветку, истечение токена
    end
    GIT->>GH: POST /git-receive-pack (pack-объекты)
    GH-->>GIT: обновление ссылок (refs)
    GH->>CI: событие push → запуск workflow
    CI->>CI: линт → тесты (3.11/3.12) → smoke
    CI->>CI: сборка образа → smoke в контейнере → Trivy
    CI->>REG: docker push (GITHUB_TOKEN, packages: write)
    D->>DC: docker compose -f docker-compose.deploy.yml up -d
    DC->>REG: docker pull (анонимно, если пакет публичный)
    DC-->>D: контейнер запущен, /health = ok
```

## 10.2. Разрешение имени (DNS): уровни и обходы

```mermaid
flowchart TB
    q["Нужно разрешить github.com"] --> sys["1. Системный DNS<br/>(роутер / провайдер / VPN)"]
    sys -->|"успех"| ok["IP получен, идём по HTTPS"]
    sys -->|"таймаут / ошибка"| doh["2. DNS-over-HTTPS<br/>https://1.1.1.1/dns-query"]
    doh -->|"успех"| ok
    doh -->|"недоступен"| hosts["3. Файл hosts<br/>(нужны права администратора)"]
    hosts -->|"успех"| ok
    hosts -->|"нет прав"| work["4. Временный обход:<br/>push на IP + Host: github.com<br/>+ отключение проверки TLS"]
    work --> risk["⚠ Небезопасно: соединение<br/>не защищено от подмены.<br/>Только разово, затем вернуть проверку"]
    risk --> fix["Правильное решение:<br/>восстановить DNS (сеть, VPN,<br/>перезапуск Docker/WSL)"]
```

**Что проверять по шагам:**

1. `powershell "Resolve-DnsName github.com"` — если таймаут, проблема в DNS, а не в Git.
2. `powershell "Test-NetConnection 1.1.1.1 -Port 53"` — есть ли вообще сеть до DNS-сервера.
3. DNS-over-HTTPS: запрос `https://1.1.1.1/dns-query?name=github.com&type=A` с заголовком
   `accept: application/dns-json` — если отвечает, значит сеть работает, а системный DNS нет.
4. `ipconfig /flushdns`, перезапуск Wi-Fi/VPN, перезапуск Docker Desktop — типовые способы
   восстановления после сбоя, вызванного сменой сетевых интерфейсов WSL2.

## 10.3. HTTPS и TLS: что именно проверяется

| Проверка | Что означает | Типичная ошибка |
| :--- | :--- | :--- |
| Цепочка сертификатов | Сертификат GitHub подписан доверенным CA | `unable to get local issuer certificate` (корпоративный прокси/CA) |
| Имя хоста (SNI) | Сертификат выписан на `github.com` | Обращение по IP без Host-заголовка даёт несовпадение имени |
| Срок действия | Сертификат не просрочен | Ошибка при неверных системных часах |
| Отзыв | Сертификат не отозван | Редко; проверяется онлайн |

**Правило безопасности.** Отключение проверки TLS (`http.sslVerify=false`) допустимо только
как разовая диагностика при недоступном DNS. Постоянное использование означает, что трафик
(включая учётные данные) может быть перехвачен. После восстановления DNS проверку необходимо
вернуть: `git config --global --unset http.sslVerify`.

## 10.4. Аутентификация: три независимых контура

| Контур | Что аутентифицируется | Чем | Права |
| :--- | :--- | :--- | :--- |
| Git push/pull | Разработчик → GitHub | Credential manager, PAT или SSH-ключ | `repo` (чтение/запись кода) |
| Публикация образа | GitHub Actions → GHCR | `secrets.GITHUB_TOKEN` (выдаётся автоматически) | `packages: write`, `security-events: write` |
| Скачивание образа | Ноутбук → GHCR | Анонимно (если пакет публичный) или `docker login` с PAT | `read:packages` |

**Важно:** это разные учётные данные. Токен, которым делается `git push`, не даёт прав на
публикацию пакетов, а `GITHUB_TOKEN` существует только внутри запущенного workflow.

## 10.5. Матрица ошибок и действий

| Симптом | Причина | Как диагностировать | Что сделать |
| :--- | :--- | :--- | :--- |
| `Could not resolve host: github.com` | Системный DNS не отвечает | `Resolve-DnsName github.com` | Перезапустить сеть/VPN/Docker, сменить DNS, при необходимости — hosts (с правами администратора) |
| `SSL certificate problem` | Прокси, неверные часы, отсутствует корневой CA | Проверить дату/время, настройки прокси | Установить корпоративный CA, исправить часы |
| `403` при push | У токена нет scope `repo`, не пройден SSO, защита ветки | Посмотреть текст ошибки GitHub | Перевыпустить PAT, пройти SSO, согласовать права |
| `404` при push | Репозиторий переименован/приватный, опечатка в URL | `git remote -v` | Исправить remote |
| Push «зависает» без вывода | Скрытый запрос учётных данных | Проверить credential manager | Настроить credential helper или использовать PAT |
| `denied` при `docker pull` | Пакет GHCR приватный | Открыть пакет в GitHub → Packages | Сделать пакет публичным или `docker login ghcr.io` |
| `Unable to resolve action …@0.28.0` | Указана несуществующая версия действия | Проверить теги действия в его репозитории | Использовать существующий тег (`v0.36.0`) |
| `ports are not available … forbidden` | Порт в зарезервированном диапазоне Windows; диапазоны пересоздаются при каждой загрузке | `netsh interface ipv4 show excludedportrange protocol=tcp` | Сменить внешний порт в `.env` (`APP_PORT`, `APP_HTTPS_PORT`) либо адрес, по которому запускается TestY |
| «Sign in to view logs» | GitHub требует авторизации для просмотра логов Actions | — | Войти в GitHub в браузере |
| `dependabot[bot]`, метка **Bot** | PR создал сервисный бот обновления зависимостей | Автор события в списке прогонов | Это норма: мержить при зелёных тестах или закрыть PR |
| Предупреждение «Node.js 20 is deprecated» | Устаревшая версия действия | Аннотация в прогоне | Обновить версии действий (в проекте — через dependabot) |
| Прогон отменён (`cancelled`) | Сработал `concurrency` при новом push | Список прогонов | Это ожидаемое поведение, не ошибка |

## 10.6. Дерево обработки ошибки доступа

```mermaid
flowchart TB
    fail["Команда завершилась ошибкой"] --> isdns{"Текст содержит<br/>Could not resolve host?"}
    isdns -->|"да"| dnsfix["Проверить DNS:<br/>Resolve-DnsName, DoH,<br/>перезапуск сети/Docker"]
    isdns -->|"нет"| istls{"SSL certificate<br/>problem?"}
    istls -->|"да"| tlsfix["Проверить часы, прокси,<br/>корпоративный CA.<br/>Не отключать проверку навсегда"]
    istls -->|"нет"| isauth{"401 / 403 /<br/>Authentication failed?"}
    isauth -->|"да"| authfix["Проверить PAT и scope,<br/>SSO, права на ветку,<br/>срок действия токена"]
    isauth -->|"нет"| isdenied{"denied / unauthorized<br/>при docker pull?"}
    isdenied -->|"да"| pkgfix["Пакет GHCR приватный:<br/>сделать публичным или<br/>docker login ghcr.io"]
    isdenied -->|"нет"| isport{"ports are not<br/>available?"}
    isport -->|"да"| portfix["Порт зарезервирован Windows:<br/>сменить внешний порт"]
    isport -->|"нет"| other["Смотреть полный вывод:<br/>HTTP-статус, текст от GitHub,<br/>лог упавшей джобы Actions"]
```

## 10.7. Dependabot и подпись «Bot»

**Dependabot** — встроенный сервис GitHub, который автоматически открывает pull request
с обновлением зависимостей. В проекте он предложил 8 PR: пять — обновления версий GitHub Actions
и три — обновления Python-пакетов (`pillow`, `pyjwt`, `reportlab`).

| Вопрос | Ответ |
| :--- | :--- |
| Почему его прогоны видны в Actions? | Dependabot пушит ветки `dependabot/...`; workflow реагирует на `push` в любую ветку |
| Что означает метка **Bot** и `dependabot[bot]`? | Это служебная учётная запись GitHub, а не человек; метка показывает тип аккаунта |
| Почему его проверки были красными? | По тем же причинам, что и `main`: ошибка сбора тестов, I001 после появления пакета `tests`, несуществующая версия `trivy-action` |
| Что делать с PR? | Мержить, когда тесты зелёные, либо закрыть (`@dependabot close`) |
| Чем полезен для защиты? | Демонстрирует управление зависимостями и автоматическое сканирование обновлений |

## 10.8. Что считается успешным итогом

1. `git push` завершается без ошибок, в GitHub появляется новый коммит.
2. В Actions появляется прогон; джобы `lint`, `test` (3.11 и 3.12), `smoke` — зелёные.
3. Джоба «Образ» публикует теги в GHCR, ссылка на пакет доступна в Summary.
4. `docker compose -f docker-compose.deploy.yml up -d` скачивает образ и поднимает приложение.
5. `GET /health` возвращает `{"status":"ok"}`.

Если на любом шаге возникла ошибка — используется матрица из раздела 10.5 и дерево из 10.6;
при ошибке в коде — лог упавшей джобы Actions (см. [09-cicd.md](09-cicd.md)).

## Связь с другими диаграммами

- Устройство пайплайна и теги образа — [09-cicd.md](09-cicd.md).
- Размещение контейнеров и порты — [04-deployment.md](04-deployment.md).
- Сценарий изменения кода во времени — [05-sequences.md](05-sequences.md), сценарий 6.
