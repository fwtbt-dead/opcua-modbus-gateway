"""Запуск веб-сервера шлюза (uvicorn) — общий код консольного режима и службы Windows."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import uvicorn

from . import SERVICE_DISPLAY_NAME, __version__
from .gateway import Gateway
from .logging_setup import setup_logging
from .web.app import create_app

log = logging.getLogger(__name__)


@dataclass
class RunningServer:
    """Дескриптор работающего сервера: позволяет остановить его из другого потока."""

    gateway: Gateway
    server: uvicorn.Server
    loop: asyncio.AbstractEventLoop

    def request_stop(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self._set_exit)
        except RuntimeError:
            pass  # цикл уже завершён

    def _set_exit(self) -> None:
        self.server.should_exit = True


class GatewayServer(uvicorn.Server):
    """uvicorn.Server с уведомлением о готовности (для открытия браузера/службы)."""

    def __init__(
        self,
        config: uvicorn.Config,
        gateway: Gateway,
        on_started: Callable[[RunningServer], None] | None = None,
    ):
        super().__init__(config)
        self._gateway = gateway
        self._on_started = on_started

    async def startup(self, sockets: list | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and self._on_started is not None:
            handle = RunningServer(self._gateway, self, asyncio.get_running_loop())
            try:
                self._on_started(handle)
            except Exception:  # pragma: no cover - защитный барьер
                log.exception("Ошибка в обработчике запуска сервера")


def _make_server(
    gateway: Gateway,
    host: str,
    port: int,
    on_started: Callable[[RunningServer], None] | None,
) -> GatewayServer:
    app = create_app(gateway)
    cfg = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_config=None,  # логированием управляет logging_setup (ротация в файл)
        access_log=False,
        timeout_graceful_shutdown=5,
        server_header=False,
    )
    return GatewayServer(cfg, gateway, on_started)


def run_gateway(
    gateway: Gateway,
    host: str,
    port: int,
    *,
    on_started: Callable[[RunningServer], None] | None = None,
) -> None:
    """Блокирующий запуск веб-сервера до его остановки (или Ctrl+C)."""

    async def _main() -> None:
        server = _make_server(gateway, host, port, on_started)
        await server.serve()

    asyncio.run(_main())


def browser_url(host: str, port: int) -> str:
    h = (host or "").strip()
    if h in ("", "0.0.0.0", "::", "*"):
        h = "127.0.0.1"
    elif ":" in h and not h.startswith("["):
        h = f"[{h}]"
    return f"http://{h}:{port}/"


def _open_browser_later(url: str, delay: float = 0.8) -> None:
    def _worker() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_worker, name="open-browser", daemon=True).start()


def run_console(
    config_path: Path | str | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    open_browser: bool = False,
) -> int:
    """Консольный режим: логи в файл и в консоль, открытие браузера по желанию.

    Возвращает код выхода: 0 — нормальная остановка, 2 — ошибка конфигурации,
    3 — не удалось занять адрес/порт веб-сервера.
    """
    try:
        gateway = Gateway(config_path)
    except Exception as exc:
        print(f"Не удалось загрузить конфигурацию: {exc}", file=sys.stderr)
        return 2

    cfg = gateway.store.config
    log_file = setup_logging(
        gateway.log_dir, cfg.general.log_level, console=True
    )
    host = (host or cfg.web.host).strip() or "127.0.0.1"
    port = int(port or cfg.web.port)
    url = browser_url(host, port)

    print("=" * 72)
    print(f" {SERVICE_DISPLAY_NAME} v{__version__}")
    print(f" Веб-интерфейс: {url}")
    print(f" Конфигурация:  {gateway.config_path}")
    print(f" Логи:          {log_file}")
    print(" Остановка: Ctrl+C")
    print("=" * 72)
    sys.stdout.flush()
    log.info(
        "Запуск веб-сервера на %s:%s (конфигурация %s)", host, port, gateway.config_path
    )

    def _on_started(handle: RunningServer) -> None:
        log.info("Веб-сервер готов: %s", url)
        if open_browser:
            _open_browser_later(url)

    # CTRL_BREAK (например, из отладчика или другого процесса) тоже должен приводить
    # к штатной остановке: uvicorn выполняет graceful shutdown и повторно поднимает
    # сигнал, поэтому подменяем обработчик на пустой, чтобы не завершаться с кодом 3.
    prev_break = None
    if hasattr(signal, "SIGBREAK"):
        try:
            prev_break = signal.signal(signal.SIGBREAK, lambda *_: None)
        except (ValueError, OSError):  # не главный поток
            prev_break = None

    try:
        run_gateway(gateway, host, port, on_started=_on_started)
    except KeyboardInterrupt:
        pass
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        log.error(
            "Веб-сервер не смог запуститься на %s:%s (код %s). "
            "Возможно, адрес или порт уже заняты — измените web.host/web.port в config.json.",
            host,
            port,
            code,
        )
        print(
            f"Не удалось запустить веб-сервер на {host}:{port} — адрес или порт уже заняты?",
            file=sys.stderr,
        )
        return code or 3
    except Exception as exc:
        log.exception("Аварийное завершение веб-сервера")
        print(f"Аварийное завершение: {exc}", file=sys.stderr)
        return 1
    finally:
        if prev_break is not None:
            try:
                signal.signal(signal.SIGBREAK, prev_break)
            except (ValueError, OSError):
                pass
    log.info("Веб-сервер остановлен")
    print("Шлюз остановлен.", flush=True)
    return 0
