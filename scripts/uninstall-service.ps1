#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Удаление службы Windows OpcUaModbusGateway.

.DESCRIPTION
    Останавливает и удаляет службу. Файлы конфигурации и журналов в
    C:\ProgramData\OpcUaModbusGateway по умолчанию сохраняются; для их удаления
    укажите -RemoveData.

.PARAMETER RemoveData
    Удалить каталог данных по умолчанию C:\ProgramData\OpcUaModbusGateway
    (config.json, логи, сертификаты).

.EXAMPLE
    .\scripts\uninstall-service.ps1

.EXAMPLE
    .\scripts\uninstall-service.ps1 -RemoveData
#>
[CmdletBinding()]
param(
    [string]$ServiceName = 'OpcUaModbusGateway',
    [switch]$RemoveData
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

$DefaultDataDir = Join-Path $env:ProgramData 'OpcUaModbusGateway'

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    if ($svc.Status -ne 'Stopped') {
        Write-Host "Останавливаю службу $ServiceName..."
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        try { $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(25)) } catch { }
        $svc.Refresh()
        if ($svc.Status -ne 'Stopped') {
            Fail "Служба не остановилась (статус: $($svc.Status)). Повторите попытку или перезагрузите компьютер."
        }
    }
    & sc.exe delete $ServiceName | Out-Null
    $gone = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 300
        if (-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) { $gone = $true; break }
    }
    if (-not $gone) {
        Fail 'Служба помечена к удалению, но ещё видна в системе. Закройте оснастку «Службы» (services.msc), при необходимости перезагрузите компьютер.'
    }
    Write-Host "Служба '$ServiceName' удалена." -ForegroundColor Green
} else {
    Write-Host "Служба '$ServiceName' не установлена — удалять нечего."
}

if ($RemoveData) {
    if (Test-Path -LiteralPath $DefaultDataDir) {
        Remove-Item -LiteralPath $DefaultDataDir -Recurse -Force
        Write-Host "Каталог данных удалён: $DefaultDataDir" -ForegroundColor Green
    } else {
        Write-Host "Каталог данных не найден: $DefaultDataDir"
    }
} elseif (Test-Path -LiteralPath $DefaultDataDir) {
    Write-Host "Каталог данных сохранён: $DefaultDataDir (удалить: -RemoveData)"
}

exit 0
