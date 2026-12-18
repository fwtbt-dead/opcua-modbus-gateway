"""Точка входа шлюза: `python -m opcmodbus [console|service|version] [опции]`.

Режимы:
  console  — веб-интерфейс и шлюз в текущем окне (по умолчанию), Ctrl+C для выхода;
  service  — работа под управлением диспетчера служб Windows (SCM);
  version  — печать версии.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import default_config_path


def _add_config_option(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--config",
        "-c",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help=f"путь к файлу конфигурации (по умолчанию {default_config_path()})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcmodbus",
        description="Шлюз OPC UA -> Modbus RTU slave с веб-интерфейсом",
    )
    parser.add_argument(
        "--config",
        "-c",
        default=None,
        metavar="PATH",
        help=f"путь к файлу конфигурации (по умолчанию {default_config_path()})",
    )
    parser.add_argument(
        "--version", action="store_true", help="показать версию и выйти"
    )
    sub = parser.add_subparsers(dest="mode", metavar="{console,service,version}")

    p_console = sub.add_parser(
        "console", help="запуск в консольном режиме (веб-интерфейс + шлюз)"
    )
    _add_config_option(p_console)
    p_console.add_argument("--host", default=None, help="адрес веб-сервера (переопределяет config)")
    p_console.add_argument(
        "--port", type=int, default=None, help="порт веб-сервера (переопределяет config)"
    )
    p_console.add_argument(
        "--no-browser", action="store_true", help="не открывать браузер автоматически"
    )

    p_service = sub.add_parser("service", help="запуск как служба Windows (вызывается SCM)")
    _add_config_option(p_service)

    sub.add_parser("version", help="показать версию и выйти")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    mode = args.mode or "console"

    if args.version or mode == "version":
        print(f"opcmodbus {__version__}")
        return 0

    config_path = getattr(args, "config", None)

    if mode == "service":
        from .service import run_service

        return run_service(config_path)

    from .runner import run_console

    return run_console(
        config_path,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )


if __name__ == "__main__":
    sys.exit(main())
