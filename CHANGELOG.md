# История версий

## 0.1.0 — 2026-12-18

Первая рабочая версия шлюза **OPC UA → Modbus RTU Slave** (Windows 10 x64, Python 3.12).

### Функциональность

- **OPC UA**: поиск серверов (хост / подсеть CIDR / диапазон / имя / endpoint, FindServers +
  GetEndpoints + TCP-проверка), подключение с анонимной или пользовательской авторизацией,
  политики безопасности `None`, `Basic256Sha256`, `Aes128_Sha256_RsaOaep`,
  `Aes256_Sha256_RsaPss`, `Basic256`, `Basic128Rsa15`; подписки с настраиваемыми
  интервалами публикации/опроса и очередью; обзор адресного пространства и разовое чтение.
- **Modbus RTU slave**: один slave (unit id 1…247), области Holding Registers (4xxxx, FC 03)
  и Input Registers (3xxxx, FC 04); записи от мастера отклоняются (`01 ILLEGAL FUNCTION`);
  до 65 535 регистров в каждой области; виртуальный порт `socket://host:port` для отладки.
- **Карта регистров**: ручное и автоматическое размещение (выравнивание по 2/4 регистра,
  плотная перепаковка), проверка конфликтов и выхода за границы; типы `bool`, `int16`,
  `uint16`, `int32`, `uint32`, `float`, `int64`, `uint64`, `double`, `string`; порядок слов
  `ABCD`/`CDAB`/`BADC`/`DCBA`; масштабирование `значение = сырое × Коэфф. + Смещение`,
  deadband, политики при ошибке `hold_last`/`zero`/`constant`; импорт CSV, экспорт CSV/XLSX.
- **Веб-интерфейс** (vanilla JS SPA, без сборки): вкладки «Серверы», «Теги», «Карта регистров»,
  «Порт и slave», «Монитор», «Система»; обновление значений и статусов по WebSocket,
  сетка регистров Modbus с обновлением раз в секунду.
- **Хранение**: `C:\ProgramData\OpcUaModbusGateway\config.json` (создаётся при первом
  запуске), пароль OPC UA — только в зашифрованном виде (Windows DPAPI, машинный контекст),
  логи с ротацией 2 МБ × 5 в `logs\gateway.log`.
- **Запуск**: консольный режим (`run-console.bat`, `python -m opcmodbus console`),
  служба Windows (`scripts\install-service.ps1` / `uninstall-service.ps1`, автозапуск,
  восстановление при сбоях), автономный `OpcUaModbusGateway.exe` (PyInstaller, onedir,
  `scripts\build-exe.ps1`).

### Проверено

- 158 автотестов pytest (кодек и порядок слов, размещение и конфликты карты, конфигурация и
  DPAPI, CSV/XLSX, Modbus RTU через `socket://`, интеграция с реальным `asyncua.Server`,
  движок — подписки → регистры, deadband, on_error, горячая перезагрузка карты, REST/WS API,
  CLI).
- Сквозные смоуки: консольный режим; служба Windows (установка → OPC UA → RTU FC 03/04 →
  стоп/старт → удаление) из исходников и из exe; веб-интерфейс в headless Edge (полный
  сценарий настройки, 0 ошибок JS).
