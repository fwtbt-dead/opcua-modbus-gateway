"""Точка входа для сборки PyInstaller (OpcUaModbusGateway.exe)."""

import sys

from opcmodbus.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
