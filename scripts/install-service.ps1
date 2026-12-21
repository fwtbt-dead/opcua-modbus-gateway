#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Установка шлюза «OPC UA -> Modbus RTU» как службы Windows (автозапуск).

.DESCRIPTION
    Создаёт службу OpcUaModbusGateway, настраивает автоматический запуск и
    восстановление при сбоях (перезапуск через 5 с, 10 с, 30 с), запускает службу.
    Если служба уже установлена, она останавливается и пересоздаётся.

    Конфигурация по умолчанию: C:\ProgramData\OpcUaModbusGateway\config.json
    (создаётся автоматически при первом запуске, редактируется через веб-интерфейс).
    Логи: C:\ProgramData\OpcUaModbusGateway\logs\gateway.log

.PARAMETER PythonPath
    Путь к python.exe, от имени которого работать службе (запуск: "<python>" -m opcmodbus service).
    Если не указан, берётся dist\OpcUaModbusGateway.exe (если собран), иначе .venv\Scripts\python.exe,
    иначе python из PATH.

.PARAMETER ExePath
    Путь к собранному OpcUaModbusGateway.exe (PyInstaller). Запуск: "<exe>" service.

.PARAMETER ConfigPath
    Нестандартный путь к config.json (передаётся службе как --config "<путь>").
    Каталог этого файла используется для журналов и сертификатов OPC UA.

.PARAMETER NoStart
    Только установить службу, не запуская её.

.EXAMPLE
    .\scripts\install-service.ps1

.EXAMPLE
    .\scripts\install-service.ps1 -ConfigPath D:\gateway\config.json -NoStart
#>
[CmdletBinding()]
param(
    [string]$ServiceName = 'OpcUaModbusGateway',
    [string]$PythonPath = '',
    [string]$ExePath = '',
    [string]$ConfigPath = '',
    [switch]$NoStart
)

$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    Write-Host "ОШИБКА: $Message" -ForegroundColor Red
    exit 1
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail 'Скрипт нужно запускать от имени администратора.'
}

$Root = Split-Path -Parent $PSScriptRoot
$DefaultDataDir = Join-Path $env:ProgramData 'OpcUaModbusGateway'
$DisplayName = 'OPC UA - Modbus RTU Gateway'
$Description = 'Шлюз OPC UA -> Modbus RTU slave: читает теги OPC UA по подпискам и передаёт значения в Holding/Input регистрах Modbus RTU slave.'

# ---------------------------------------------------------------- выбор программы
$file = ''
$isExe = $false
if ($ExePath) {
    if (-not (Test-Path -LiteralPath $ExePath)) { Fail "Не найден файл, указанный в -ExePath: $ExePath" }
    $file = (Resolve-Path -LiteralPath $ExePath).Path
    $isExe = $true
} elseif ($PythonPath) {
    if (-not (Test-Path -LiteralPath $PythonPath)) { Fail "Не найден файл, указанный в -PythonPath: $PythonPath" }
    $file = (Resolve-Path -LiteralPath $PythonPath).Path
} else {
    $exeCandidates = @(
        (Join-Path $PSScriptRoot 'OpcUaModbusGateway.exe'),
        (Join-Path $Root 'dist\OpcUaModbusGateway\OpcUaModbusGateway.exe'),
        (Join-Path $Root 'dist\OpcUaModbusGateway.exe')
    )
    foreach ($c in $exeCandidates) {
        if (Test-Path -LiteralPath $c) {
            $file = (Resolve-Path -LiteralPath $c).Path
            $isExe = $true
            break
        }
    }
    if (-not $file) {
        $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
        if (Test-Path -LiteralPath $venvPy) {
            $file = (Resolve-Path -LiteralPath $venvPy).Path
        } else {
            $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
            if ($cmd) { $file = $cmd.Source }
            else { Fail 'Не найден ни dist\OpcUaModbusGateway.exe, ни .venv\Scripts\python.exe, ни python в PATH. Укажите -PythonPath или -ExePath.' }
        }
    }
}

if (-not $isExe -and ($file -notlike '*python*.exe')) { $isExe = $true }

$argList = if ($isExe) { 'service' } else { '-m opcmodbus service' }

if ($ConfigPath) {
    if (-not [System.IO.Path]::IsPathRooted($ConfigPath)) {
        $ConfigPath = Join-Path (Get-Location).Path $ConfigPath
    }
    $ConfigPath = [System.IO.Path]::GetFullPath($ConfigPath)
    $argList += ' --config "' + $ConfigPath + '"'
}
$binPath = '"' + $file + '" ' + $argList

$configFile = if ($ConfigPath) { $ConfigPath } else { Join-Path $DefaultDataDir 'config.json' }
$dataDir = Split-Path -Parent $configFile
$logFile = Join-Path (Join-Path $dataDir 'logs') 'gateway.log'

Write-Host "Программа службы: $binPath"

# ---------------------------------------------------------------- старая служба
$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "Служба $ServiceName уже установлена — останавливаю и удаляю старую версию..."
    if ($existing.Status -ne 'Stopped') {
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        try { $existing.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(25)) } catch { }
    }
    & sc.exe delete $ServiceName | Out-Null
    $gone = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 300
        if (-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) { $gone = $true; break }
    }
    if (-not $gone) {
        Fail 'Не удалось удалить старую службу. Закройте оснастку «Службы» (services.msc) и повторите попытку.'
    }
}

# ---------------------------------------------------------------- создание службы
try {
    New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName $DisplayName -StartupType Automatic | Out-Null
} catch {
    Fail "Не удалось создать службу: $($_.Exception.Message)"
}
& sc.exe description $ServiceName $Description | Out-Null
& sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/10000/restart/30000 | Out-Null
& sc.exe failureflag $ServiceName 1 | Out-Null

Write-Host "Служба '$ServiceName' создана (автозапуск, перезапуск при сбоях)." -ForegroundColor Green

# ---------------------------------------------------------------- запуск
if (-not $NoStart) {
    try {
        Start-Service -Name $ServiceName
        $svc = Get-Service -Name $ServiceName
        $svc.WaitForStatus('Running', [TimeSpan]::FromSeconds(25))
    } catch {
        $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
        $status = if ($svc) { $svc.Status } else { 'неизвестно' }
        Write-Host "Служба не запустилась (статус: $status)." -ForegroundColor Red
        Write-Host "Проверьте журнал: $logFile"
        exit 1
    }
    Write-Host "Служба '$ServiceName' запущена." -ForegroundColor Green
}

# ---------------------------------------------------------------- итог
$webHost = '127.0.0.1'
$webPort = 8080
if (Test-Path -LiteralPath $configFile) {
    try {
        $cfg = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.web.host -and $cfg.web.host -notin @('0.0.0.0', '::')) { $webHost = $cfg.web.host }
        if ($cfg.web.port) { $webPort = [int]$cfg.web.port }
        Write-Host ''
        Write-Host "Текущий сервер OPC UA в конфигурации: $($cfg.opc.endpoint)"
        Write-Host "Текущий COM-порт в конфигурации:      $($cfg.serial.port) ($($cfg.serial.baudrate) бод, slave $($cfg.slave.unit_id))"
    } catch {
        Write-Host "Предупреждение: не удалось прочитать $configFile ($($_.Exception.Message))" -ForegroundColor Yellow
    }
}

Write-Host ''
Write-Host "  Веб-интерфейс:  http://${webHost}:${webPort}/"
Write-Host "  Конфигурация:   $configFile"
Write-Host "  Логи:           $logFile"
Write-Host ''
Write-Host 'Управление: services.msc или Start-Service / Stop-Service / Restart-Service OpcUaModbusGateway'
Write-Host 'Удаление:   .\scripts\uninstall-service.ps1'
exit 0
