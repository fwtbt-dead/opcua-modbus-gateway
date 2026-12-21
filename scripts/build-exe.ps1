<#
.SYNOPSIS
    Сборка автономного исполняемого файла OpcUaModbusGateway.exe (PyInstaller, onedir).

.DESCRIPTION
    Результат: dist\OpcUaModbusGateway\OpcUaModbusGateway.exe (каталог целиком нужно
    распространять вместе с файлами рядом). Дополнительно создаётся архив
    dist\OpcUaModbusGateway-<версия>.zip; в него кладутся exe, _internal,
    install-service.ps1, uninstall-service.ps1 и README.txt.

    Собранный exe поддерживает те же режимы:
        OpcUaModbusGateway.exe console [--no-browser] [--host ...] [--port ...] [--config ...]
        OpcUaModbusGateway.exe service [--config ...]
        OpcUaModbusGateway.exe version
    Установка службы из exe:
        .\scripts\install-service.ps1 -ExePath .\dist\OpcUaModbusGateway\OpcUaModbusGateway.exe

.PARAMETER PythonPath
    Python, в окружении которого установлены зависимости и PyInstaller.
    По умолчанию .venv\Scripts\python.exe, иначе python из PATH.

.PARAMETER Clean
    Удалить каталоги build и dist перед сборкой.

.EXAMPLE
    .\scripts\build-exe.ps1 -Clean
#>
[CmdletBinding()]
param(
    [string]$PythonPath = '',
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

if ($PythonPath) {
    if (-not (Test-Path -LiteralPath $PythonPath)) { Write-Host "ОШИБКА: не найден $PythonPath" -ForegroundColor Red; exit 1 }
    $py = (Resolve-Path -LiteralPath $PythonPath).Path
} else {
    $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPy) {
        $py = (Resolve-Path -LiteralPath $venvPy).Path
    } else {
        $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
        if (-not $cmd) { Write-Host 'ОШИБКА: не найден python.exe (укажите -PythonPath).' -ForegroundColor Red; exit 1 }
        $py = $cmd.Source
    }
}

Write-Host "Python: $py"
& $py -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'PyInstaller не установлен — устанавливаю...'
    & $py -m pip install "pyinstaller>=6.10" --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { Write-Host 'ОШИБКА: не удалось установить PyInstaller.' -ForegroundColor Red; exit 1 }
}

$version = (& $py -c "import opcmodbus; print(opcmodbus.__version__)" 2>$null | Select-Object -Last 1)
if (-not $version) { $version = '0.0.0' }

if ($Clean) {
    foreach ($d in @('build', 'dist')) {
        $p = Join-Path $Root $d
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
    }
}

Push-Location $Root
try {
    & $py -m PyInstaller --noconfirm --clean `
        --distpath (Join-Path $Root 'dist') `
        --workpath (Join-Path $Root 'build\pyinstaller') `
        (Join-Path $Root 'packaging\OpcUaModbusGateway.spec')
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
if ($code -ne 0) { Write-Host "ОШИБКА: сборка PyInstaller завершилась с кодом $code" -ForegroundColor Red; exit $code }

$outDir = Join-Path $Root 'dist\OpcUaModbusGateway'
$exe = Join-Path $outDir 'OpcUaModbusGateway.exe'
if (-not (Test-Path -LiteralPath $exe)) { Write-Host "ОШИБКА: не найден результат сборки $exe" -ForegroundColor Red; exit 1 }

# Скрипты установки/удаления службы и README кладём рядом с exe в архив
Copy-Item -LiteralPath (Join-Path $Root 'scripts\install-service.ps1') -Destination $outDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'scripts\uninstall-service.ps1') -Destination $outDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'packaging\README-release.txt') -Destination (Join-Path $outDir 'README.txt') -Force

$zip = Join-Path $Root ("dist\OpcUaModbusGateway-{0}.zip" -f $version)
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $outDir '*') -DestinationPath $zip -CompressionLevel Optimal

Write-Host ''
Write-Host 'Сборка завершена:' -ForegroundColor Green
Write-Host "  Exe:   $exe"
Write-Host "  Архив: $zip"
Write-Host "  Проверка: & '$exe' version"
exit 0
