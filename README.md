# OPC UA → Modbus Slave — шлюз с веб-интерфейсом

Шлюз для Windows 10: находит OPC UA серверы в локальной сети, подключается к выбранному
серверу, читает теги **по подпискам** (OPC UA Subscriptions) и публикует значения в
**Holding Registers (4xxxx)** и **Input Registers (3xxxx)** одного Modbus slave — по COM-порту
(**Modbus RTU**) либо по TCP (**Modbus RTU over TCP** / **Modbus TCP**). Настройка и
мониторинг — через веб-интерфейс в браузере, работа — как служба Windows с конфигурационным
файлом `C:\ProgramData\OpcUaModbusGateway\config.json`.

```
┌──────────────┐  OPC UA (подписки)   ┌───────────────────────────┐  Modbus slave  ┌──────────────┐
│ OPC UA сервер│ ───────────────────► │  Шлюз (служба Windows)    │ ────────────► │ Modbus-мастер│
│  (PLC/SCADA) │   чтение тегов       │  веб-UI :8080 + движок    │  FC 03 / 04   │ (COM / TCP)  │
└──────────────┘                      └───────────────────────────┘  только чтение└──────────────┘
```

Направление строго **OPC UA → Modbus**: записи от Modbus-мастера (FC 05/06/15/16 и т.п.)
отклоняются исключением `01 ILLEGAL FUNCTION`.

![Карта регистров](docs/screenshots/map.png)

## Возможности

- Поиск OPC UA серверов: один хост, подсеть `192.168.1.0/24`, диапазон `192.168.1.10-30`,
  имя хоста, готовый endpoint; FindServers/GetEndpoints + проверка TCP-порта.
- Просмотр адресного пространства OPC UA сервера (дерево узлов), разовое чтение значений,
  автоматическое определение типа регистра (`float`, `int16`, `bool`, `string`, …).
- Подключение с анонимной авторизацией или логином/паролем, выбор политики и режима
  безопасности (None, Basic256Sha256, Aes128_Sha256_RsaOaep, Aes256_Sha256_RsaPss, Basic256, Basic128Rsa15).
- Карта регистров: ручное и автоматическое размещение (с выравниванием по 2/4 регистра
  или плотной перепаковкой), проверка конфликтов и выхода за границы области.
- Типы данных: `bool`, `int16`, `uint16`, `int32`, `uint32`, `float`, `int64`, `uint64`,
  `double`, `string` (UTF-8, задаваемой длины); порядок слов `ABCD / CDAB / BADC / DCBA`.
- Масштабирование `значение = сырое × Коэфф. + Смещение`, зона нечувствительности (deadband).
- Глобальная политика качества OPC UA для всех тегов: передавать значения только при `Good`
  либо при `Good` и `Uncertain`; при недостоверном качестве/ошибке/потере связи в регистры
  тега записывается маркер недостоверности (для `float`/`double` — `+Inf`, для целых типов —
  максимальное значение типа).
- Импорт/экспорт карты в CSV и XLSX.
- Монитор в реальном времени: значения тегов (WebSocket), hex-содержимое регистров,
  сетка регистров Modbus с периодическим обновлением.
- Транспорт Modbus slave: **Modbus RTU** (COM-порт, RS-485/RS-232), **Modbus RTU over TCP**
  (RTU-кадры с CRC16 поверх TCP) и **Modbus TCP** (MBAP поверх TCP); для TCP-режимов
  задаётся адрес прослушивания и порт (по умолчанию `0.0.0.0:502`).
- Горячее применение изменений: карта регистров перестраивается без перезапуска порта;
  смена OPC/транспорта/порта/slave перезапускает движок автоматически.
- Пароль OPC UA в `config.json` хранится только в зашифрованном виде (Windows DPAPI,
  машинный контекст — расшифровывается и службой под LocalSystem).
- Логи с ротацией (2 МБ × 5 файлов) в `logs\gateway.log`.
- Служба Windows с автозапуском и восстановлением при сбоях; скрипты установки/удаления.
- Сборка автономного `OpcUaModbusGateway.exe` (PyInstaller).

## Быстрый старт (служба уже установлена)

1. Откройте **http://127.0.0.1:8080/** (если служба установлена скриптом — см. ниже).
2. Вкладка **«Серверы»**: укажите адрес OPC UA сервера (`opc.tcp://192.168.1.10:4840` или
   просто `192.168.1.10`), при необходимости логин/пароль, нажмите
   **«Проверить подключение»**, затем **«Сохранить настройки OPC»**.
   Кнопка «Найти серверы» ищет серверы по адресу/подсети.
3. Вкладка **«Теги»**: откройте нужную папку, нажмите **«＋ В карту»** у нужных переменных.
4. Вкладка **«Карта регистров»**: нажмите **«Авторазмещение»** (назначит свободные адреса
   и сохранит) или задайте адреса вручную и нажмите **«Сохранить карту»**.
   Область (Holding/Input), тип, порядок слов, масштаб и прочее редактируются в таблице.
5. Вкладка **«Порт и slave»**: выберите транспорт — **Modbus RTU** (COM-порт или введите
   вручную, скорость, биты, чётность, стоп-биты, таймаут), **Modbus RTU over TCP** или
   **Modbus TCP** (адрес прослушивания и порт TCP). Укажите адрес slave (1–247) и размеры
   областей Holding/Input. Нажмите **«Сохранить порт и slave»**.
6. Вкладка **«Монитор»**: статусы, значения тегов и регистры Modbus в реальном времени.

После настройки шлюз работает автоматически (в службе — с автозапуском при старте Windows).

| Серверы | Теги |
|---|---|
| ![Серверы](docs/screenshots/servers.png) | ![Теги](docs/screenshots/tags.png) |

| Монитор |
|---|
| ![Монитор](docs/screenshots/monitor.png) |

## Запуск

### Вариант 1: из исходников (Python 3.12, Windows 10 x64)

```powershell
cd C:\Distr\OpenCode
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

Консольный режим (открывает браузер, Ctrl+C — остановка):

```powershell
.\run-console.bat
# или
.\.venv\Scripts\python.exe -X utf8 -m opcmodbus console
```

Параметры командной строки:

```
opcmodbus [--config PATH] console [--host ADDR] [--port PORT] [--no-browser]
opcmodbus [--config PATH] service   # запускается диспетчером служб Windows (SCM)
opcmodbus version
```

`--host` / `--port` переопределяют `web.host` / `web.port` из конфигурации только на время
запуска. Без `--config` используется `C:\ProgramData\OpcUaModbusGateway\config.json`
(переменные окружения `OPCMODBUS_CONFIG` и `OPCMODBUS_DATA_DIR` позволяют задать другой путь).

При первом запуске `config.json` создаётся автоматически со значениями по умолчанию
(OPC UA `opc.tcp://localhost:4840`, транспорт `rtu` — Modbus RTU, COM1 9600 8N1,
TCP-адрес `0.0.0.0:502` для сетевых режимов, slave 1, области по 1000 регистров,
веб-сервер `127.0.0.1:8080`, автозапуск шлюза).

### Вариант 2: готовый exe

Собранный дистрибутив: `dist\OpcUaModbusGateway\OpcUaModbusGateway.exe` (каталог
`dist\OpcUaModbusGateway` нужно распространять целиком) или архив
`dist\OpcUaModbusGateway-0.3.0.zip`.

```powershell
.\dist\OpcUaModbusGateway\OpcUaModbusGateway.exe console      # веб-интерфейс + шлюз
.\dist\OpcUaModbusGateway\OpcUaModbusGateway.exe version
```

### Служба Windows

Скрипты в `scripts\` (запуск **от имени администратора**):

```powershell
# установить службу (по умолчанию из dist\OpcUaModbusGateway\OpcUaModbusGateway.exe, если он собран;
# иначе из .venv\Scripts\python.exe), включить автозапуск, запустить
powershell -ExecutionPolicy Bypass -File .\scripts\install-service.ps1

# только из исходников (venv python)
powershell -ExecutionPolicy Bypass -File .\scripts\install-service.ps1 -PythonPath .\.venv\Scripts\python.exe

# нестандартный файл конфигурации (каталог файла станет каталогом данных: логи, сертификаты)
powershell -ExecutionPolicy Bypass -File .\scripts\install-service.ps1 -ConfigPath D:\gateway\config.json

# только установить, не запускать
powershell -ExecutionPolicy Bypass -File .\scripts\install-service.ps1 -NoStart

# удалить службу (конфигурация и логи сохраняются; -RemoveData удаляет и каталог данных)
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall-service.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall-service.ps1 -RemoveData
```

Что делает `install-service.ps1`:

- создаёт службу `OpcUaModbusGateway` (отображаемое имя «OPC UA - Modbus RTU Gateway»)
  с командой запуска `"<exe или python>" service [--config "..."]` (для python:
  `"<python.exe>" -m opcmodbus service`), тип запуска — автоматически;
- настраивает восстановление при сбоях: перезапуск через 5 с, 10 с, 30 с (сброс счётчика
  через 24 ч);
- если служба уже установлена — останавливает и пересоздаёт её;
- запускает службу и печатает адрес веб-интерфейса, пути конфигурации и логов.

Служба работает под учётной записью `LocalSystem`. Управление: `services.msc`,
`Start-Service OpcUaModbusGateway`, `Stop-Service OpcUaModbusGateway`,
`Restart-Service OpcUaModbusGateway`.

> **Смена адреса/порта веб-сервера** (`web.host` / `web.port` на вкладке «Система»)
> применяется после перезапуска службы: `Restart-Service OpcUaModbusGateway`.

## Веб-интерфейс

Шапка: индикаторы состояния шлюза / OPC UA / Modbus, кнопки «Старт», «Стоп», «Перезапуск»
и индикатор WebSocket-соединения.

| Вкладка | Назначение |
|---|---|
| **Серверы** | Поиск серверов в сети (хост, подсеть, диапазон, имя, endpoint), просмотр и выбор endpoint'ов, параметры подключения OPC UA (политика/режим безопасности, логин, пароль, таймаут, интервалы публикации/опроса, очередь подписки), кнопки «Проверить подключение», «Получить endpoints», «Сохранить настройки OPC». |
| **Теги** | Дерево узлов OPC UA (папки открываются кликом, «↑ Наверх», «⟳ Обновить»), типы OPC UA, предлагаемый тип регистров, значения и качество, кнопка «＋ В карту». Используются настройки со вкладки «Серверы» (сохранённые или введённые в форме). |
| **Карта регистров** | Блок глобальной политики качества OPC UA (`Good` / `Good+Uncertain`); таблица тегов: вкл/название/NodeId/область/адрес/ссылка 4xxxx-3xxxx/тип/длина строки/порядок слов/коэфф./смещение/зона нечувствительности/комментарий/статус. Авторазмещение, перепаковка, добавление, дублирование, удаление, импорт CSV, экспорт CSV/XLSX, сохранение и отмена изменений; устаревшие `on_error`/`error_value` сохранены только для совместимости. |
| **Порт и slave** | Выбор транспорта: **Modbus RTU** (COM-порт из списка или вручную, в т.ч. `socket://host:port`; скорость, биты данных, чётность, стоп-биты, таймаут), **Modbus RTU over TCP** или **Modbus TCP** (адрес прослушивания `0.0.0.0`/`127.0.0.1`/IP, порт TCP, по умолчанию 502); адрес slave и размеры областей Holding/Input. |
| **Монитор** | Карточки состояния (шлюз, OPC UA, Modbus, теги), таблица значений тегов в реальном времени (статус, регистр, масштабированное и сырое значение, hex регистров, время, ошибка) и сетка регистров Modbus (область, начальный адрес, количество 16/32/64/125; обновление раз в секунду). |
| **Система** | Адрес/порт веб-сервера, автозапуск шлюза, уровень логирования, пути к конфигурации/логам/сертификатам, версия. |

Изменения в карте регистров применяются «на лету» (без перезапуска Modbus-порта); теги с
конфликтами адресов или выходом за границы области не записываются и подсвечиваются на
вкладке (бейдж с числом ошибок). Сохранение параметров OPC/транспорта/порта/slave при
работающем шлюзе перезапускает движок, а из состояния «ошибка» (например, после ввода
правильного COM-порта или свободного TCP-порта) — запускает его заново.

## Карта регистров

- **Область**: `Holding` — Holding Registers (4xxxx, функция 03), `Input` — Input Registers
  (3xxxx, функция 04). Coils и Discrete Inputs не используются.
- **Адрес** — с нуля в пределах области: `0` → `40001` (Holding) или `30001` (Input).
  Размер областей задаётся на вкладке «Порт и slave» (по умолчанию 1000 регистров каждая).
- **Типы и число регистров**: `bool`, `int16`, `uint16` — 1; `int32`, `uint32`, `float` — 2;
  `int64`, `uint64`, `double` — 4; `string` — `length` регистров (1…125, UTF-8 с нулевым
  дополнением, усечение по длине).
- **Порядок слов** (для многобайтовых значений и строк):
  `ABCD` — big-endian без перестановки; `CDAB` — перестановка соседних 16-битных слов;
  `BADC` — перестановка байт внутри каждого слова; `DCBA` — полный обратный порядок байт.
- **Масштабирование**: `значение = сырое OPC × Коэфф. + Смещение`. В регистры пишется
  `round(значение)` (округление half away from zero) с ограничением диапазона типа для
  целых типов, либо само значение для `float`/`double`. `NaN`/`Inf` считаются ошибкой
  кодирования. Целые без масштабирования (коэфф. 1, смещение 0) записываются без потери
  точности 64-битных значений.
- **Зона нечувствительности (deadband)** — в масштабированных единицах: если изменение
  меньше deadband, регистры не перезаписываются (значение и время обновления тега при этом
  обновляются). Для `bool`/`string` не применяется.
- **Глобальная политика качества OPC UA** (блок «Качество OPC UA» на вкладке «Карта регистров»):
  `quality_mode = "good_only"` — значение пишется в регистры только при статусе OPC UA `Good`;
  `quality_mode = "good_or_uncertain"` — при `Good` или `Uncertain`. Настройка действует на все
  теги; при её смене движок перезапускается. При недостоверном статусе (`Uncertain` в режиме
  `good_only`, любой `Bad`), ошибке кодирования/подписки/записи, ожидании данных или потере связи
  в регистры активного тега записывается маркер недостоверности:

  | Тип данных | Маркер в регистрах |
  |---|---|
  | `float`, `double` | `+Inf` (выше максимального конечного значения) |
  | `int16`, `int32`, `int64` | максимум типа (`0x7FFF`, `0x7FFFFFFF`, `0x7FFFFFFFFFFFFFFF`) |
  | `uint16`, `uint32`, `uint64` | максимум типа (все биты = 1) |
  | `bool` | `0xFFFF` (не `0`/`1`) |
  | `string` | все регистры строки = `0xFFFF` |

  Маркер кодируется с тем же порядком слов, что и обычные значения. Для целых типов значение
  выше максимума в 16-битный регистр не помещается, поэтому зарезервирован сам максимум —
  учитывайте, что реальное значение, равное максимуму типа, неотличимо от маркера.
  Устаревшие поля карты `on_error`/`error_value` загружаются для совместимости, но в рантайме
  не используются; при старте/потере связи маркер пишется сразу.
- **Авторазмещение** («Авторазмещение») — назначает адреса только тегам без адреса, первое
  подходящее свободное место, с выравниванием адреса по числу регистров (2 или 4) при
  включённом флажке «Выравнивать по 2/4 регистра». **«Перепаковать всё»** — переназначает
  адреса всем тегам плотно с адреса 0. Обе операции сразу сохраняют и применяют карту.
  Теги, для которых не хватило места, остаются без адреса (предупреждение).
- **Конфликты** (пересечение диапазонов адресов в одной области, выход за границу области,
  пустой NodeId) показываются списком под таблицей; клик по замечанию подсвечивает строку.
- **Импорт CSV**: разделитель `;` или `,`, первая строка — заголовки. Колонки:
  `name; node_id; enabled; area; address; modbus_ref; datatype; word_order; gain; offset;
  length; on_error; error_value; deadband; comment` (обязателен только `node_id`; если
  `address` пуст, адрес берётся из `modbus_ref`: `40001` → Holding 0, `30001` → Input 0,
  `0…65535` → адрес с нуля; колонка `registers` при импорте не используется).
  Поддерживаются псевдонимы области (`HR`, `IR`, `4xxxx`, `3xxxx`, …), типов (`real`,
  `word`, `dint`, `boolean`, …); колонки `on_error`/`error_value` читаются для совместимости,
  но на запись в регистры не влияют (действует глобальный `quality_mode` и маркер).
  Импорт только заменяет или дополняет черновик карты — для применения нажмите «Сохранить карту».
- **Экспорт**: CSV (`;`, UTF-8 с BOM — открывается в Excel) и XLSX (`/api/map/export?format=csv|xlsx`).

### Проверка Modbus без COM-порта и сетевые режимы

- **Modbus RTU over TCP**: выберите этот транспорт, укажите адрес прослушивания (например,
  `127.0.0.1`) и порт (например, `5020`). Шлюз откроет TCP-сервер, ожидающий RTU-кадры
  (unit id + PDU + CRC16); подойдёт любой Modbus-мастер с режимом «RTU over TCP», а для
  отладки — сырые RTU-кадры по TCP (см. `tests/test_modbus_tcp.py`).
- **Modbus TCP**: тот же адрес/порт, но мастер работает стандартным Modbus TCP (MBAP-заголовок);
  типичный порт — `502` (см. `tests/test_modbus_tcp.py`).
- В режиме **Modbus RTU** по-прежнему можно указать виртуальный COM-порт
  `socket://127.0.0.1:5020` — pymodbus поднимет TCP-сервер с RTU-фреймером на этом адресе
  (используется в `tests/test_modbus_rtu.py`). Для реального оборудования укажите `COM3`
  (и т.п.) и параметры линии.

## Конфигурация

Файл: `C:\ProgramData\OpcUaModbusGateway\config.json` (создаётся при первом запуске).
Каталог данных (по умолчанию `C:\ProgramData\OpcUaModbusGateway`): `config.json`,
`logs\gateway.log` (+ ротация `gateway.log.1`…`gateway.log.5`), `certs\` (сертификат
клиента OPC UA для защищённых соединений). Если служба запущена с `--config <путь>`,
каталогом данных считается каталог этого файла.

```json
{
  "version": 1,
  "quality_mode": "good_only",
  "opc": {
    "endpoint": "opc.tcp://192.168.1.10:4840",
    "security_policy": "None",
    "security_mode": "None",
    "username": "",
    "password_enc": "",
    "timeout": 10.0,
    "publishing_interval": 250,
    "sampling_interval": 250,
    "queue_size": 10
  },
  "transport": {
    "mode": "rtu",
    "host": "0.0.0.0",
    "port": 502
  },
  "serial": {
    "port": "COM3",
    "baudrate": 9600,
    "bytesize": 8,
    "parity": "N",
    "stopbits": 1,
    "timeout": 0.2
  },
  "slave": { "unit_id": 1, "holding_size": 1000, "input_size": 1000 },
  "register_map": [
    {
      "id": "t1", "node_id": "ns=2;s=Line1.Temperature", "name": "Температура",
      "enabled": true, "area": "holding", "address": 0, "datatype": "float",
      "word_order": "ABCD", "length": 1, "gain": 1.0, "offset": 0.0,
      "on_error": "hold_last", "error_value": 0.0, "deadband": 0.0, "comment": ""
    }
  ],
  "web": { "host": "127.0.0.1", "port": 8080 },
  "general": { "autostart": true, "log_level": "INFO" }
}
```

- `quality_mode`: `good_only` (по умолчанию) — передавать данные только при OPC UA `Good`;
  `good_or_uncertain` — передавать при `Good` и `Uncertain`; в остальных случаях в регистры
  пишется маркер недостоверности. Старые `config.json` без `quality_mode` загружаются как
  `good_only`. Поля `on_error`/`error_value` в `register_map` сохранены для совместимости и
  игнорируются движком.
- `transport.mode`: `rtu` — Modbus RTU на COM-порту (`serial.*`), `rtu_tcp` — Modbus RTU
  over TCP, `tcp` — Modbus TCP. Для `rtu_tcp`/`tcp` шлюз слушает `transport.host:transport.port`
  (по умолчанию `0.0.0.0:502`; `0.0.0.0` — все интерфейсы, `127.0.0.1` — только локально).
  Старые `config.json` без секции `transport` работают как Modbus RTU.
- `serial.parity`: `N` / `E` / `O` / `M` / `S`; `stopbits`: `1`, `1.5`, `2`;
  `bytesize`: `5`…`8`.
- `opc.security_policy`: `None`, `Basic256Sha256`, `Aes128_Sha256_RsaOaep`,
  `Aes256_Sha256_RsaPss`, `Basic256`, `Basic128Rsa15`; `security_mode`: `None` (только с
  политикой `None`), `Sign`, `SignAndEncrypt`.
- `opc.publishing_interval` — 50…60000 мс, `sampling_interval` — 0…60000 мс,
  `queue_size` — 1…1000, `timeout` — 0.5…300 с.
- `general.autostart` — запускать ли движок (подключение к OPC UA и Modbus) сразу при
  старте веб-сервера/службы. `general.log_level`: `DEBUG`, `INFO`, `WARNING`, `ERROR`.
- `web.host`: `127.0.0.1` — только локально; `0.0.0.0` — доступ из локальной сети
  (**без аутентификации** — используйте осознанно).

Пароль OPC UA: в файле хранится только поле `opc.password_enc` — Windows DPAPI
(`CRYPTPROTECT_LOCAL_MACHINE`, base64). Открытый текст пароля не попадает ни в файл,
ни в ответы API (`GET /api/config` возвращает только признак `password_set`). При смене
учётной записи/компьютера пароль нужно ввести заново. В API: поле `password` отсутствует
или `null` — пароль не менять; `""` — очистить; непустая строка — заменить. Очистка
`username` также очищает пароль.

Правка `config.json` вручную возможна, но требует перезапуска службы; через веб-интерфейс
изменения применяются сразу.

## Логи и диагностика

- Файл `logs\gateway.log` (UTF-8), ротация 2 МБ × 5 файлов; в консольном режиме — дубль в
  консоль. Уровень — `general.log_level`.
- Ошибки запуска движка, подключения OPC UA, открытия COM-порта видны в шапке
  веб-интерфейса, на вкладке «Монитор» и в логе.
- Типичные проблемы:
  - *«COM-порт COM3 не открыт»* — порт занят другой программой, не существует или неверны
    параметры; проверьте диспетчер устройств и вкладку «Порт и slave».
  - *«Не удалось открыть TCP 0.0.0.0:502 (Modbus TCP): …»* — порт уже занят другой
    программой (например, другим Modbus-сервером) или адрес недоступен; укажите свободный
    порт/адрес на вкладке «Порт и slave».
  - *«OPC: нет связи»* — неверный endpoint, сервер недоступен, брандмауэр, либо не
    совпадают политика/режим безопасности; проверьте кнопкой «Проверить подключение».
  - *Веб-интерфейс не открывается после смены порта* — перезапустите службу и откройте
    новый адрес.
  - *Служба не запускается* — смотрите `logs\gateway.log` и журнал Windows
    («Просмотр событий» → «Журналы Windows» → «Система», источник `OpcUaModbusGateway`).
- При работе службы под LocalSystem сертификат клиента OPC UA создаётся в
  `<каталог данных>\certs`; при первом подключении к серверу с защитой сервер может
  потребовать доверять этому сертификату.

## Сборка exe

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Clean
```

Скрипт при необходимости устанавливает PyInstaller в окружение и собирает
`dist\OpcUaModbusGateway\OpcUaModbusGateway.exe` (onedir) и архив
`dist\OpcUaModbusGateway-<версия>.zip`. Спецификация — `packaging\OpcUaModbusGateway.spec`,
точка входа — `packaging\entry.py`. Собранный exe поддерживает `console`, `service`,
`version`; для установки службы из exe используйте
`install-service.ps1 -ExePath <путь к exe>` (или просто `install-service.ps1` — собранный
exe в `dist\` выбирается автоматически).

## Разработка и тесты

История версий — в [CHANGELOG.md](CHANGELOG.md).

```powershell
# все тесты (включая интеграционные с реальным asyncua.Server и RTU-обменом)
.\.venv\Scripts\python.exe -X utf8 -m pytest -q

# быстрый прогон без интеграционных
.\.venv\Scripts\python.exe -X utf8 -m pytest -q -k "not opc and not engine and not end_to_end"
```

Покрытие: кодек, маркеры недостоверности и раскладка слов, размещение/конфликты карты,
конфигурация и DPAPI, экспорт/импорт CSV/XLSX, Modbus RTU / RTU over TCP / Modbus TCP slave
(реальный RTU- и TCP-обмен), интеграция с OPC UA сервером (подключение, browse, read,
безопасность), движок (подписки → регистры, глобальные режимы `good_only`/`good_or_uncertain`,
маркеры при ошибке/потере связи, deadband, горячая перезагрузка карты, перезапуск при смене
параметров), REST/WebSocket API, командная строка и запуск.

Структура проекта:

```
src/opcmodbus/
  __main__.py        точка входа CLI (console / service / version)
  runner.py          запуск uvicorn, консольный режим, браузер
  service.py         служба Windows (pywin32)
  gateway.py         связка ConfigStore + BridgeEngine + подписчики WS
  engine.py          движок: подписки OPC UA -> кодирование -> регистры Modbus
  config.py          модель конфигурации, ConfigStore, DPAPI-шифрование пароля
  secrets.py         Windows DPAPI
  logging_setup.py   логирование с ротацией
  mapping/           модель карты, кодек, авторазмещение/проверка, CSV/XLSX
  opc/               discovery (поиск серверов), client (сессия, browse, read)
  modbus/slave.py    Modbus slave: RTU (COM), RTU over TCP, Modbus TCP (pymodbus SimDevice, только чтение)
  web/app.py         FastAPI: REST + WebSocket + статика
  web/static/        веб-интерфейс (index.html, app*.js, style.css, favicon.svg)
scripts/             install-service.ps1, uninstall-service.ps1, build-exe.ps1
packaging/           entry.py, OpcUaModbusGateway.spec
tests/               pytest-тесты
```

## REST API (кратко)

Интерактивная документация — **http://127.0.0.1:8080/api/docs** (OpenAPI —
`/api/openapi.json`).

| Метод и путь | Назначение |
|---|---|
| `GET /api/status` | Полное состояние: движок, публичный конфиг, значения тегов, карта, пути. |
| `GET /api/meta` | Справочники (политики, режимы, области, типы данных, порядок слов, on_error). |
| `GET /api/config`, `PUT /api/config` | Чтение / частичное обновление секций `opc`, `transport`, `serial`, `slave`, `web`, `general` и `quality_mode`. |
| `POST /api/engine/start\|stop\|restart` | Управление движком. |
| `POST /api/discovery/probe` | Проверить один сервер (`{target, timeout}`) → endpoint'ы. |
| `POST /api/discovery/scan` | Сканирование (`{target, port?, timeout}`): хост, CIDR, диапазон. |
| `POST /api/opc/endpoints` | GetEndpoints по адресу. |
| `POST /api/opc/test` | Проверка подключения с параметрами из формы (или сохранёнными). |
| `POST /api/opc/browse` | Список узлов (`{node_id?, connection?, limit?}`). |
| `POST /api/opc/read` | Разовое чтение значений (`{node_ids, connection?}`). |
| `GET /api/map`, `PUT /api/map` | Карта регистров: чтение / сохранение (`{mappings}`). |
| `POST /api/map/auto` | Авторазмещение (`{repack, align, start, mappings?}`), сохраняет и применяет. |
| `POST /api/map/import` | Разбор CSV (`{csv}`) → `{mappings, errors}` (без сохранения). |
| `GET /api/map/export?format=csv\|xlsx` | Экспорт карты файлом. |
| `GET /api/serial/ports` | Список COM-портов, текущий порт, подсказка про `socket://`. |
| `GET /api/registers?area=holding\|input&start=&count=` | Значения регистров (count 1…125; если шлюз не запущен — `available:false`). |
| `WS /ws` | Сначала `{type:"snapshot"}`, затем события `{type:"status"}` и `{type:"values"}`. |

## Ограничения

- Только OPC UA (OPC DA не поддерживается) и только чтение OPC UA → Modbus; запись в
  регистры со стороны Modbus-мастера отклоняется.
- Один Modbus slave на экземпляр шлюза в одном из транспортов: Modbus RTU (COM-порт),
  Modbus RTU over TCP или Modbus TCP; без coils/discrete inputs. Modbus TCP работает без
  TLS/Modbus Security; шлюз является TCP-сервером (slave), а не клиентом.
- Веб-интерфейс не имеет аутентификации — по умолчанию слушает `127.0.0.1`. Не открывайте
  его в недоверенную сеть без дополнительных мер (брандмауэр, reverse-proxy с авторизацией).
- Пароль OPC UA шифруется DPAPI в машинном контексте: любой локальный администратор
  компьютера может расшифровать его (как и любой другой секрет службы).
