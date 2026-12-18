@echo off
rem OPC UA -> Modbus RTU gateway: console mode (web UI opens in browser).
rem Extra arguments are passed through, e.g.:  run-console.bat --config D:\gw\config.json --no-browser
setlocal
set "ROOT=%~dp0"

if exist "%ROOT%dist\OpcUaModbusGateway\OpcUaModbusGateway.exe" (
    "%ROOT%dist\OpcUaModbusGateway\OpcUaModbusGateway.exe" console %*
    goto :done
)
if exist "%ROOT%dist\OpcUaModbusGateway.exe" (
    "%ROOT%dist\OpcUaModbusGateway.exe" console %*
    goto :done
)
if exist "%ROOT%.venv\Scripts\python.exe" (
    "%ROOT%.venv\Scripts\python.exe" -X utf8 -m opcmodbus console %*
    goto :done
)
python -X utf8 -m opcmodbus console %*

:done
if errorlevel 1 (
    echo.
    echo Gateway exited with an error. Press any key to close this window.
    pause >nul
)
endlocal
