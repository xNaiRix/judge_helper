# Доступ по локальной сети и HTTPS

Сетевой стенд запускает приложение и Caddy — шлюз, который принимает зашифрованные соединения HTTPS и передаёт запросы приложению. Компьютер со стендом и устройства участников должны быть в одной сети.

## Запуск стенда

1. Запустите Docker Desktop. Подготовьте корневой `.env` по [шаблону](../../../.env.example). Укажите `JUDGE_IMAGE` с адресом готового образа, `APP_HTTPS_PORT` и `APP_SECRET_KEY` длиной не менее 32 символов.
2. В корне проекта выполните `.\deploy.cmd`. Скрипт запустит контейнеры и перевыпустит сертификат, если в нём отсутствует текущий адрес компьютера.
3. На компьютере со стендом проверьте `https://127.0.0.1:<APP_HTTPS_PORT>/health`. Ожидаемый ответ — `{"status":"ok"}`. Шлюз — единственная точка доступа к сетевому стенду.
4. На другом устройстве откройте `https://<адрес-компьютера>:<APP_HTTPS_PORT>/`. Используйте имя, указанное в сертификате, или текущий IP-адрес. Имя с суффиксом `.local` требует, чтобы устройства поддерживали поиск имён в локальной сети.

Если сертификат уже подготовлен, стенд можно запустить без проверки адреса командой `docker compose -f docker-compose.deploy.yml up -d`. Для остановки выполните `docker compose -f docker-compose.deploy.yml down`.

## Сертификат

Сертификат учебного стенда самоподписанный. Передайте на устройства только файл `deploy-certs/judge-helper.crt`. Закрытый ключ хранится в томе Docker `judge-helper-demo_certs`.

| Устройство | Действие |
| --- | --- |
| Windows | Откройте файл сертификата. Выберите «Локальный компьютер» → «Доверенные корневые центры сертификации». Перезапустите браузер. |
| Android | Откройте настройки безопасности и выберите установку сертификата центра сертификации. |
| iPhone и iPad | Установите скачанный профиль, затем включите полное доверие в настройках сертификатов. |

После перевыпуска повторите установку. Если доступ по старому IP не работает, повторно запустите `.\deploy.cmd` и откройте адрес, который вывел скрипт. Для смены имени компьютера или ручного перевыпуска задайте в PowerShell переменные `$hostnameForCertificate` и `$ipv4ForCertificate` с именем и адресом компьютера. Выполните команды из корня проекта.

```powershell
New-Item -ItemType Directory -Force -Path deploy-certs | Out-Null
docker run --rm -v judge-helper-demo_certs:/certs alpine/openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes -keyout /certs/key.pem -out /certs/cert.pem -subj '/CN=judge-helper' -addext "subjectAltName=DNS:localhost,DNS:$hostnameForCertificate,DNS:$hostnameForCertificate.local,IP:127.0.0.1,IP:$ipv4ForCertificate"
docker run --rm -v judge-helper-demo_certs:/src -v "${PWD}:/out" alpine cp /src/cert.pem /out/deploy-certs/judge-helper.crt
docker compose -f docker-compose.deploy.yml up -d --force-recreate gateway
```

Формат команды соответствует [скрипту запуска](../../../deploy.ps1).

## Типовые проблемы

| Симптом | Что проверить |
| --- | --- |
| Docker сообщает, что порт недоступен | Посмотрите занятые диапазоны командой `netsh interface ipv4 show excludedportrange protocol=tcp`. Выберите свободный порт в `.env` и повторите запуск. |
| Сайт открывается только на компьютере со стендом | Проверьте, что устройства в одной сети и брандмауэр разрешает входящие подключения на выбранные порты. Если имя `.local` недоступно, проверьте по IP. |
| HTTPS недоступен | Проверьте контейнер шлюза командой `docker compose -f docker-compose.deploy.yml logs gateway` и наличие сертификата. |
