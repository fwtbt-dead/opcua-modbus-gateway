"""Modbus RTU slave на последовательном порту (pymodbus 3.16, API SimDevice).

Регистры разделены на две независимые области:
  * holding — Holding Registers (функции 3/6/16, чтение мастером);
  * input   — Input Registers (функция 4, чтение мастером).

Запись со стороны мастера отклоняется (шлюз односторонний: OPC UA -> Modbus).
Внутренние обновления выполняются прямой записью в массивы регистров
SimRuntime, минуя проверки мастера.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import Protocol

from ..config import AppConfig

log = logging.getLogger(__name__)

AREA_HOLDING = "holding"
AREA_INPUT = "input"
AREAS = (AREA_HOLDING, AREA_INPUT)


class ModbusSlaveError(Exception):
    """Не удалось запустить Modbus RTU slave."""


class RegisterStore(Protocol):
    """Интерфейс хранилища регистров (общий для боевого и тестового режимов)."""

    def write(self, area: str, address: int, values: list[int]) -> None: ...
    def read(self, area: str, address: int, count: int) -> list[int]: ...
    def clear(self) -> None: ...


class MemoryStore:
    """Простое in-memory хранилище регистров (используется в тестах)."""

    def __init__(self, holding_size: int, input_size: int):
        self._blocks: dict[str, list[int]] = {
            AREA_HOLDING: [0] * holding_size,
            AREA_INPUT: [0] * input_size,
        }

    @property
    def sizes(self) -> dict[str, int]:
        return {k: len(v) for k, v in self._blocks.items()}

    def write(self, area: str, address: int, values: list[int]) -> None:
        block = self._blocks[area]
        if address < 0 or address + len(values) > len(block):
            raise IndexError(
                f"запись {len(values)} рег. с адреса {address} вне области {area} "
                f"(размер {len(block)})"
            )
        block[address : address + len(values)] = [int(v) & 0xFFFF for v in values]

    def read(self, area: str, address: int, count: int) -> list[int]:
        block = self._blocks[area]
        if address < 0 or count < 1 or address + count > len(block):
            raise IndexError(
                f"чтение {count} рег. с адреса {address} вне области {area} "
                f"(размер {len(block)})"
            )
        return list(block[address : address + count])

    def clear(self) -> None:
        for block in self._blocks.values():
            block[:] = [0] * len(block)


class SimRegisterStore:
    """Хранилище поверх SimRuntime pymodbus: те же массивы, что читает RTU-сервер."""

    def __init__(self, server, unit_id: int):
        core = server.context
        devices = getattr(core, "devices", None)
        if not devices or unit_id not in devices:
            raise ModbusSlaveError("Не удалось получить SimRuntime устройства pymodbus")
        runtime = devices[unit_id]
        blocks = getattr(runtime, "block", {})
        try:
            h = blocks["h"]
            i = blocks["i"]
            if h[0] != 0 or i[0] != 0:
                raise ModbusSlaveError("Неожиданная начальная адресация блоков pymodbus")
            self._blocks: dict[str, list[int]] = {AREA_HOLDING: h[2], AREA_INPUT: i[2]}
        except (KeyError, IndexError, TypeError) as exc:
            raise ModbusSlaveError(
                "Внутренняя структура pymodbus не соответствует ожидаемой (SimRuntime.block)"
            ) from exc

    @property
    def sizes(self) -> dict[str, int]:
        return {k: len(v) for k, v in self._blocks.items()}

    def write(self, area: str, address: int, values: list[int]) -> None:
        block = self._blocks[area]
        if address < 0 or address + len(values) > len(block):
            raise IndexError(
                f"запись {len(values)} рег. с адреса {address} вне области {area} "
                f"(размер {len(block)})"
            )
        block[address : address + len(values)] = [int(v) & 0xFFFF for v in values]

    def read(self, area: str, address: int, count: int) -> list[int]:
        block = self._blocks[area]
        if address < 0 or count < 1 or address + count > len(block):
            raise IndexError(
                f"чтение {count} рег. с адреса {address} вне области {area} "
                f"(размер {len(block)})"
            )
        return list(block[address : address + count])

    def clear(self) -> None:
        for block in self._blocks.values():
            block[:] = [0] * len(block)


def make_sim_device(unit_id: int, holding_size: int, input_size: int):
    """Создать SimDevice с двумя областями регистров и запретом записи мастером."""
    from pymodbus.constants import ExcCodes
    from pymodbus.simulator import DataType as SimDataType
    from pymodbus.simulator import SimData, SimDevice

    async def reject_writes(
        function_code, start_address, address, count, current_registers, set_values
    ):
        # set_values is None для запросов чтения; для записи — список значений
        if set_values is not None:
            return ExcCodes.ILLEGAL_FUNCTION
        return None

    return SimDevice(
        id=unit_id,
        simdata=(
            # (coils, discrete inputs, holding registers, input registers)
            [SimData(address=0, count=1, values=False, datatype=SimDataType.BITS)],
            [SimData(address=0, count=1, values=False, datatype=SimDataType.BITS)],
            [SimData(address=0, count=holding_size, values=0, datatype=SimDataType.REGISTERS)],
            [SimData(address=0, count=input_size, values=0, datatype=SimDataType.REGISTERS)],
        ),
        action=reject_writes,
    )


class ModbusSlaveRunner:
    """Жизненный цикл Modbus RTU slave на COM-порту."""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.store: SimRegisterStore | None = None
        self._server = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        from pymodbus.framer import FramerType
        from pymodbus.server import ModbusSerialServer

        s = self.cfg.serial
        slave = self.cfg.slave
        try:
            sim_device = make_sim_device(slave.unit_id, slave.holding_size, slave.input_size)
            server = ModbusSerialServer(
                context=sim_device,
                framer=FramerType.RTU,
                port=s.port,
                baudrate=s.baudrate,
                bytesize=s.bytesize,
                parity=s.parity,
                stopbits=s.stopbits,
                timeout=s.timeout,
                reconnect_delay=2,
                # Чужие адреса (и broadcast) молча игнорируем: на линии RS-485
                # slave не должен отвечать на запросы к другим устройствам.
                ignore_missing_devices=True,
            )
        except Exception as exc:
            raise ModbusSlaveError(f"Не удалось создать Modbus RTU slave: {exc}") from exc

        store = SimRegisterStore(server, slave.unit_id)
        self._server = server
        self.store = store
        self._task = asyncio.create_task(server.serve_forever(), name="modbus-rtu-slave")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        while True:
            if self._task.done():
                exc = None
                with suppress(Exception):
                    exc = self._task.exception()
                self._task = None
                self._server = None
                self.store = None
                detail = str(exc) if exc else "сервер завершился сразу после запуска"
                raise ModbusSlaveError(
                    f"COM-порт {s.port} не открыт ({s.baudrate} {s.bytesize}{s.parity}{s.stopbits:g}): {detail}"
                )
            if getattr(server, "transport", None) is not None:
                break
            if loop.time() > deadline:
                await self._abort(server)
                raise ModbusSlaveError(f"COM-порт {s.port}: превышен таймаут открытия")
            await asyncio.sleep(0.02)

        log.info(
            "Modbus RTU slave запущен: %s %d %d%s%g, адрес %d, HR %d, IR %d",
            s.port, s.baudrate, s.bytesize, s.parity, s.stopbits,
            slave.unit_id, slave.holding_size, slave.input_size,
        )

    async def _abort(self, server) -> None:
        task, self._task = self._task, None
        self._server = None
        self.store = None
        with suppress(Exception):
            await server.shutdown()
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def stop(self) -> None:
        server, task = self._server, self._task
        self._server = None
        self._task = None
        self.store = None
        if task is None:
            return
        if task.done():
            with suppress(Exception):
                task.exception()
            return
        if server is not None:
            with suppress(Exception):
                await server.shutdown()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=3.0)
        except asyncio.TimeoutError:
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        except asyncio.CancelledError:
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
            raise
        except Exception:
            pass
        log.info("Modbus RTU slave остановлен (%s)", self.cfg.serial.port)
