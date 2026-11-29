# Обёртка для запуска «Помощника судьи» вместо прямой команды
#   docker compose -f docker-compose.deploy.yml up -d
#
# Что делает:
#   1. Определяет текущий IPv4-адрес компьютера в сети Wi-Fi.
#   2. Сверяет его с адресами в самоподписанном сертификате (volume judge-helper-demo_certs):
#      если адреса в сертификате нет — перегенерирует сертификат с новым IP,
#      обновляет копию deploy-certs/judge-helper.crt и помечает шлюз к пересозданию.
#   3. Запускает docker compose -f docker-compose.deploy.yml up -d
#      (порты и образ берутся из .env; при изменённом сертификате шлюз пересоздаётся).
#
# Доменное имя https://laptop-hqcn8irf.local:<APP_HTTPS_PORT>/ при смене IP работает
# без всяких действий — его разрешает mDNS, имя в сертификате от IP не зависит.
# Скрипт нужен только для того, чтобы доступ по прямому IP тоже открывался без
# предупреждения о несовпадении имени.

$ErrorActionPreference = 'Continue'
$proj = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $proj
$composeFile = 'docker-compose.deploy.yml'

# --- 1. Текущий IPv4 ---
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.InterfaceAlias -like '*Беспроводная*' -and $_.IPAddress -notlike '169.254.*' } |
        Select-Object -First 1).IPAddress
if (-not $ip) {
    # Wi-Fi выключен — пробуем любой «настоящий» адрес 192.168.* без виртуальных адаптеров
    $ip = (Get-NetIPAddress -AddressFamily IPv4 |
            Where-Object { $_.IPAddress -like '192.168.*' -and $_.InterfaceAlias -notlike 'vEthernet*' } |
            Select-Object -First 1).IPAddress
}
if (-not $ip) {
    Write-Host 'Wi-Fi-адрес не найден — сертификат не проверяем, просто запускаю контейнеры'
} else {
    Write-Host "Текущий адрес в сети: $ip"

    # --- 2. Адреса, вписанные в текущий сертификат ---
    $certIps = docker run --rm -v judge-helper-demo_certs:/certs alpine/openssl x509 `
        -in /certs/cert.pem -noout -ext subjectAltName 2>$null |
        Select-String -Pattern 'IP Address:' |
        ForEach-Object { ([regex]::Matches($_.Line, '\d+\.\d+\.\d+\.\d+') | ForEach-Object { $_.Value }) }

    if ($certIps -contains $ip) {
        Write-Host 'Сертификат уже содержит текущий адрес — обновление не требуется'
    } else {
        Write-Host "В сертификате нет адреса $ip (есть: $($certIps -join ', ')) — перегенерирую сертификат"
        docker run --rm -v judge-helper-demo_certs:/certs alpine/openssl req -x509 `
            -newkey rsa:2048 -sha256 -days 825 -nodes `
            -keyout /certs/key.pem -out /certs/cert.pem `
            -subj '/CN=judge-helper' `
            -addext "subjectAltName=DNS:localhost,DNS:laptop-hqcn8irf,DNS:laptop-hqcn8irf.local,IP:127.0.0.1,IP:$ip" 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Host 'ОШИБКА: не удалось перегенерировать сертификат'
            exit 1
        }
        docker run --rm -v judge-helper-demo_certs:/src -v "${proj}:/out" alpine `
            cp /src/cert.pem /out/deploy-certs/judge-helper.crt
        Write-Host 'Сертификат обновлён; копия deploy-certs/judge-helper.crt перезаписана'
    }
}

# --- 3. Запуск стека; при изменённом сертификате шлюз пересоздаётся ---
if ($ip -and ($certIps -notcontains $ip)) {
    docker compose -f $composeFile up -d --force-recreate gateway
    docker compose -f $composeFile up -d
} else {
    docker compose -f $composeFile up -d
}
if ($LASTEXITCODE -ne 0) {
    Write-Host ''
    Write-Host 'ОШИБКА ЗАПУСКА. Частые причины:'
    Write-Host '  1) Docker Desktop не запущен — откройте его и дождитесь «Engine running»;'
    Write-Host '  2) порт из .env попал в зарезервированный диапазон Windows — проверьте:'
    Write-Host '     netsh interface ipv4 show excludedportrange protocol=tcp'
    exit 1
}
Write-Host ''
Write-Host 'Готово. HTTPS: https://laptop-hqcn8irf.local:<APP_HTTPS_PORT>  или  https://<ваш-IP>:<APP_HTTPS_PORT>'
