"""Служба Windows для шлюза (pywin32): запуск веб-сервера и движка под управлением SCM.

Служба регистрируется скриптом scripts/install-service.ps1 (sc.exe create) с binPath
"<python.exe>" -m opcmodbus service   либо   "<OpcUaModbusGateway.exe>" service.
"""

from __future__ import annotations

import logging
import sys
import win32event
import win32service
import win32serviceutil
import servicemanager

from . import SERVICE_DISPLAY_NAME, SERVICE_NAME, __version__
from .config import default_config_path
from .gateway import Gateway
from .logging_setup import setup_logging
from .runner import RunningServer, browser_url, run_gateway

log = logging.getLogger(__name__)

SERVICE_DESCRIPTION = (
    "Шлюз OPC UA -> Modbus RTU slave: читает теги OPC UA по подпискам и передаёт "
    "значения в Holding/Input регистрах Modbus RTU slave. Веб-интерфейс: "
    "http://127.0.0.1:8080 (адрес и порт задаются в config.json)."
)

# Путь к конфигурации, переданный в командной строке (--config); None — путь по умолчанию.
_config_path: str | None = None


class OpcModbusService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY_NAME
    _svc_description_ = SERVICE_DESCRIPTION

    def __init__(self, args):
        super().__init__(args)
        self.stop_event = win32event.CreateEvent(None, 0, 0, None)
        self._handle: RunningServer | None = None
        self._stop_requested = False

    # ------------------------------------------------------------- SCM callbacks

    def SvcStop(self) -> None:
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self._stop_requested = True
        handle = self._handle
        if handle is not None:
            log.info("Получен запрос на остановку службы — останавливаю шлюз")
            handle.request_stop()
        else:
            log.info("Запрос на остановку службы получен до готовности веб-сервера")

    def SvcDoRun(self) -> None:
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, f"v{__version__}"),
        )
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 - служба не должна падать с трейсбеком
            log.exception("Служба %s аварийно завершилась", SERVICE_NAME)
            try:
                servicemanager.LogErrorMsg(
                    f"{SERVICE_NAME}: аварийное завершение службы: {exc}"
                )
            except Exception:
                pass
        finally:
            win32event.SetEvent(self.stop_event)

    # ---------------------------------------------------------------- работа

    def _run(self) -> None:
        config_path = _config_path or str(default_config_path())
        gateway = Gateway(config_path)
        cfg = gateway.store.config
        log_file = setup_logging(
            gateway.log_dir, cfg.general.log_level, console=False
        )
        host, port = cfg.web.host, cfg.web.port
        log.info(
            "Служба %s v%s запускается: конфигурация %s, веб-сервер %s:%s, лог %s",
            SERVICE_NAME,
            __version__,
            gateway.config_path,
            host,
            port,
            log_file,
        )
        if self._stop_requested:
            log.info("Остановка запрошена до запуска веб-сервера — выходим")
            return

        def _on_started(handle: RunningServer) -> None:
            self._handle = handle
            log.info(
                "Служба запущена: веб-интерфейс %s, шлюз %s",
                browser_url(host, port),
                "автозапуск" if cfg.general.autostart else "остановлен (autostart=false)",
            )
            if self._stop_requested:
                handle.request_stop()

        try:
            run_gateway(gateway, host, port, on_started=_on_started)
        except (KeyboardInterrupt, SystemExit) as exc:
            # SystemExit(3) выбрасывает uvicorn, если не удалось занять адрес/порт
            code = getattr(exc, "code", None)
            log.error(
                "Веб-сервер службы не смог запуститься на %s:%s (код %s): "
                "проверьте, не занят ли порт другой программой",
                host,
                port,
                code,
            )
            try:
                servicemanager.LogErrorMsg(
                    f"{SERVICE_NAME}: не удалось запустить веб-сервер на {host}:{port} "
                    f"(порт занят?). Подробности в {log_file}"
                )
            except Exception:
                pass
            return
        log.info("Служба %s остановлена", SERVICE_NAME)


def run_service(config_path: str | None = None) -> int:
    """Точка входа режима `service`: подключение к диспетчеру служб Windows."""
    global _config_path
    _config_path = str(config_path) if config_path else None
    try:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OpcModbusService)
        servicemanager.StartServiceCtrlDispatcher()
    except Exception as exc:  # pywintypes.error / OSError (1063 — не запущено SCM)
        print(
            "Режим 'service' предназначен для запуска диспетчером служб Windows.\n"
            "Установите службу скриптом scripts\\install-service.ps1 или запустите\n"
            "'opcmodbus console' для работы в консольном режиме.\n"
            f"Подробности: {exc}",
            file=sys.stderr,
        )
        return 1
    return 0
