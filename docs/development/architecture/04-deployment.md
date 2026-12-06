# Схема развёртывания

```mermaid
flowchart TB
    subgraph cloud["Облако: GitHub (внешняя система)"]
        repo["Репозиторий xNaiRix/judge_helper<br/><i>[Storage: Git]</i>"]
        runner["GitHub Actions runner<br/><i>[Container: ubuntu-latest]</i>"]
        registry["GHCR<br/><i>[Registry]</i><br/>judge-helper:latest"]
        repo -->|"событие push / PR"| runner
        runner -->|"docker push"| registry
    end

    subgraph laptop["Ноутбук команды (Windows 11)"]
        subgraph docker["Docker Desktop (WSL2)"]
            subgraph deploy["Стек «Локальный деплой» (docker-compose.deploy.yml)"]
                gw["HTTPS-шлюз Caddy<br/><i>[Container: caddy:2-alpine]</i><br/>8443 внутри, APP_HTTPS_PORT снаружи"]
                appc["API-приложение + Веб-интерфейс<br/><i>[Container: образ из GHCR]</i><br/>8000 внутри сети Docker"]
                vol[("Volume judge_data<br/><i>[Storage]</i><br/>judge_helper.db")]
                certs[("Volume certs<br/><i>[Storage]</i><br/>cert.pem + key.pem")]
                gw -->|"HTTP внутри сети Docker"| appc
                appc --- vol
                gw --- certs
            end
        end

        subgraph devzone["Рабочее окружение разработчика (без Docker)"]
            venv["Python venv<br/>uvicorn --app-dir src<br/>порт 8000"]
            pytest["pytest + coverage"]
            venv --- pytest
        end

        browser["Браузер на ноутбуке<br/><i>[Внешний]</i>"]
        lan["Телефон или ноутбук коллеги<br/>в той же сети Wi-Fi<br/><i>[Внешний]</i>"]
        browser -->|"https://127.0.0.1:APP_HTTPS_PORT"| gw
        browser -->|"http://127.0.0.1:8000"| venv

        lan -->|"HTTPS: APP_HTTPS_PORT"| gw
    end

    registry -.->|"docker pull<br/>(pull_policy: always)"| appc
    devpc["Разработчик"] -->|"git push"| repo
    devpc -->|"запуск тестов"| venv
```

| Компонент | Как подключиться |
| --- | --- |
| Сетевой стенд | Caddy принимает HTTPS на порту `APP_HTTPS_PORT` и передаёт запросы приложению на порт 8000 внутри сети Docker. |
| Разработка | Uvicorn по умолчанию работает на `127.0.0.1:8000`. При локальной сборке Docker из каталога `app` внешний порт задаётся через `APP_PORT`. |
| Test IT | Отдельный облачный сервис, доступный через браузер. |

При старте приложение создаёт отсутствующие таблицы и применяет миграции. База хранится в томе Docker `judge_data`, сертификат и ключ шлюза — в томе `certs`. В [инструкции сетевого стенда](../instructions/доступ_по_локальной_сети_и_https.md) приведены порядок запуска, проверка доступности и установка сертификата.

[Сборка и публикация образа](09-cicd.md) и [настройка передачи результатов в Test IT](../instructions/test_it.md).
