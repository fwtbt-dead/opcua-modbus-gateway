# -*- mode: python ; coding: utf-8 -*-
"""Спецификация PyInstaller: dist/OpcUaModbusGateway/OpcUaModbusGateway.exe (onedir).

Сборка:  .\\scripts\\build-exe.ps1   либо   pyinstaller packaging\\OpcUaModbusGateway.spec --noconfirm
"""

from pathlib import Path

ROOT = Path(SPECPATH).parent
STATIC = ROOT / "src" / "opcmodbus" / "web" / "static"

hiddenimports = [
    # pywin32: служба Windows и DPAPI
    "win32timezone",
    "win32serviceutil",
    "win32service",
    "win32event",
    "win32crypt",
    "servicemanager",
    "pywintypes",
    # uvicorn: выбор реализаций через строковые импорты
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_sansio_impl",
    "uvicorn.lifespan.on",
    "websockets",
    "websockets.asyncio",
    "websockets.asyncio.server",
    # OPC UA (шифрование/сертификаты) и Excel-экспорт
    "cryptography",
    "openpyxl",
    "asyncua.crypto.security_policies",
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[(str(STATIC), "opcmodbus/web/static")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PySide6", "IPython", "pytest", "pytest_asyncio"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpcUaModbusGateway",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # консольный режим выводит баннер; служба работает с console=True без окна
    disable_windowed_traceback=False,
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="OpcUaModbusGateway",
)
