@echo off
rem Запуск приложения «Помощник судьи»: подхват текущего IPv4 из Wi-Fi,
rem обновление самоподписанного сертификата при смене адреса и docker compose up -d.
rem Эквивалент ручных действий: docker compose -f docker-compose.deploy.yml up -d
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy.ps1"
