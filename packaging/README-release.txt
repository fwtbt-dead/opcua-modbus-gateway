OPC UA -> Modbus slave: шлюз с веб-интерфейсом (Windows x64)
Версия 0.3.0

Состав архива:
  OpcUaModbusGateway.exe   — шлюз (консоль / служба Windows)
  _internal\               — зависимости PyInstaller (не удалять и не переносить отдельно)
  install-service.ps1      — установка службы Windows OpcUaModbusGateway
  uninstall-service.ps1    — удаление службы Windows
  README.txt               — этот файл

Быстрый запуск без установки службы:
  .\OpcUaModbusGateway.exe console
  Веб-интерфейс откроется в браузере: http://127.0.0.1:8080/
  Конфигурация и данные по умолчанию: C:\ProgramData\OpcUaModbusGateway\config.json
  Логи: C:\ProgramData\OpcUaModbusGateway\logs\gateway.log
  Проверка версии: .\OpcUaModbusGateway.exe version

Установка службы (PowerShell от имени администратора):
  Распакуйте весь архив в постоянную папку, например C:\Distr\OpcUaModbusGateway
  Откройте PowerShell в этой папке и выполните:
    powershell -ExecutionPolicy Bypass -File .\install-service.ps1
  Скрипт сам найдёт OpcUaModbusGateway.exe рядом с собой, зарегистрирует службу
  с автозапуском, настроит перезапуск при сбоях и запустит её.

  Параметры install-service.ps1:
    -ExePath <путь>    явный путь к OpcUaModbusGateway.exe
    -ConfigPath <путь> использовать другой config.json
    -NoStart           установить службу без запуска

Удаление службы (PowerShell от имени администратора):
    powershell -ExecutionPolicy Bypass -File .\uninstall-service.ps1
  Удалить также папку данных и конфигурацию:
    powershell -ExecutionPolicy Bypass -File .\uninstall-service.ps1 -RemoveData
  (удаляется C:\ProgramData\OpcUaModbusGateway)

Управление службой:
  Start-Service OpcUaModbusGateway
  Stop-Service OpcUaModbusGateway
  Restart-Service OpcUaModbusGateway
  Get-Service OpcUaModbusGateway

Обновление версии:
  1. Остановите службу: Stop-Service OpcUaModbusGateway
  2. Замените файлы шлюза (конфигурация в C:\ProgramData\OpcUaModbusGateway сохраняется)
  3. Запустите службу: Start-Service OpcUaModbusGateway

Важно: папка _internal должна находиться рядом с OpcUaModbusGateway.exe.
