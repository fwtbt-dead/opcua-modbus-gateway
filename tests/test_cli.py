"""Тесты командной строки и вспомогательных функций запуска (без поднятия сервера)."""

from __future__ import annotations

import pytest

from opcmodbus import __version__
from opcmodbus.__main__ import build_parser, main
from opcmodbus.runner import browser_url


def test_version_subcommand(capsys):
    assert main(["version"]) == 0
    assert __version__ in capsys.readouterr().out


def test_version_flag(capsys):
    assert main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out


def test_parser_defaults_and_console_options():
    p = build_parser()
    a = p.parse_args([])
    assert a.mode is None and a.config is None and a.version is False

    a = p.parse_args(["console", "--host", "0.0.0.0", "--port", "9000", "--no-browser"])
    assert a.mode == "console"
    assert a.host == "0.0.0.0"
    assert a.port == 9000
    assert a.no_browser is True
    assert a.config is None


def test_parser_config_before_and_after_subcommand():
    p = build_parser()
    a = p.parse_args(["--config", r"D:\gw\config.json", "console"])
    assert a.mode == "console" and a.config == r"D:\gw\config.json"
    a = p.parse_args(["console", "--config", r"D:\gw\config.json"])
    assert a.mode == "console" and a.config == r"D:\gw\config.json"
    a = p.parse_args(["service", "--config", r"D:\gw\config.json"])
    assert a.mode == "service" and a.config == r"D:\gw\config.json"


@pytest.mark.parametrize(
    "host,port,expected",
    [
        ("127.0.0.1", 8080, "http://127.0.0.1:8080/"),
        ("0.0.0.0", 9000, "http://127.0.0.1:9000/"),
        ("::", 8080, "http://127.0.0.1:8080/"),
        ("192.168.1.5", 80, "http://192.168.1.5:80/"),
        ("::1", 8080, "http://[::1]:8080/"),
        ("", 8080, "http://127.0.0.1:8080/"),
    ],
)
def test_browser_url(host, port, expected):
    assert browser_url(host, port) == expected


def test_console_bad_config_returns_2(tmp_path, capsys):
    bad = tmp_path / "config.json"
    bad.write_text("{ это не json", encoding="utf-8")
    assert main(["--config", str(bad), "console", "--no-browser"]) == 2
    assert "Не удалось загрузить конфигурацию" in capsys.readouterr().err


def test_console_bad_values_returns_2(tmp_path, capsys):
    bad = tmp_path / "config.json"
    bad.write_text('{"serial": {"baudrate": 1}}', encoding="utf-8")
    assert main(["console", "--config", str(bad), "--no-browser"]) == 2
    assert capsys.readouterr().err
