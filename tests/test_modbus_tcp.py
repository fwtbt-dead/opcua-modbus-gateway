"""Интеграционные тесты Modbus slave в режимах RTU over TCP и Modbus TCP.

Шлюз поднимает TCP-сервер на 127.0.0.1:<свободный порт>, тест подключается
обычным TCP-сокетом и шлёт:
  * rtu_tcp — RTU-кадры (unit id + PDU + CRC16);
  * tcp     — кадры Modbus TCP (MBAP-заголовок + unit id + PDU).
"""

from __future__ import annotations

import asyncio
import socket
import struct
from contextlib import suppress

import pytest

from opcmodbus.config import AppConfig
from opcmodbus.modbus.slave import ModbusSlaveError, ModbusSlaveRunner


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def check_crc(frame: bytes) -> bytes:
    assert len(frame) >= 4
    body, crc = frame[:-2], frame[-2:]
    assert struct.unpack("<H", crc)[0] == crc16(body), "неверная CRC в ответе"
    return body


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Link:
    def __init__(self, mode: str, runner: ModbusSlaveRunner, reader, writer):
        self.mode = mode
        self.runner = runner
        self.reader = reader
        self.writer = writer

    def frame(self, unit: int, pdu: bytes, tid: int = 1) -> bytes:
        if self.mode == "rtu_tcp":
            body = bytes([unit]) + pdu
            return body + struct.pack("<H", crc16(body))
        return struct.pack(">HHHB", tid, 0, 1 + len(pdu), unit) + pdu

    async def transact(
        self, unit: int, pdu: bytes, resp_pdu_len: int, tid: int = 1, timeout: float = 3.0
    ) -> bytes:
        """Отправить запрос и вернуть PDU ответа (начиная с кода функции)."""
        self.writer.write(self.frame(unit, pdu, tid))
        await self.writer.drain()
        if self.mode == "rtu_tcp":
            frame = await asyncio.wait_for(
                self.reader.readexactly(1 + resp_pdu_len + 2), timeout
            )
            body = check_crc(frame)
            assert body[0] == unit
            return body[1:]
        frame = await asyncio.wait_for(
            self.reader.readexactly(7 + resp_pdu_len), timeout
        )
        trans, proto, length, runit = struct.unpack(">HHHB", frame[:7])
        assert (trans, proto, length, runit) == (tid, 0, 1 + resp_pdu_len, unit)
        return frame[7:]


def make_cfg(mode: str, port: int) -> AppConfig:
    cfg = AppConfig()
    cfg.transport.mode = mode
    cfg.transport.host = "127.0.0.1"
    cfg.transport.port = port
    cfg.slave.unit_id = 1
    cfg.slave.holding_size = 100
    cfg.slave.input_size = 50
    return cfg


@pytest.fixture(params=["rtu_tcp", "tcp"])
async def link(request):
    mode = request.param
    port = free_port()
    runner = ModbusSlaveRunner(make_cfg(mode, port))
    await runner.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        yield Link(mode, runner, reader, writer)
    finally:
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()
        await runner.stop()


async def test_read_holding_registers(link):
    store = link.runner.store
    store.write("holding", 10, [0x1234, 0xABCD])
    pdu = await link.transact(1, bytes([3, 0, 10, 0, 2]), 6, tid=0x1234)
    assert pdu == bytes([3, 4, 0x12, 0x34, 0xAB, 0xCD])


async def test_read_input_registers(link):
    store = link.runner.store
    store.write("input", 5, [7, 0xFFFF, 0])
    pdu = await link.transact(1, bytes([4, 0, 5, 0, 3]), 8, tid=7)
    assert pdu == bytes([4, 6, 0, 7, 0xFF, 0xFF, 0, 0])


async def test_live_update_is_visible_to_master(link):
    store = link.runner.store
    store.write("holding", 0, [0])
    pdu = await link.transact(1, bytes([3, 0, 0, 0, 1]), 4)
    assert pdu[2:4] == b"\x00\x00"
    # «пришло новое значение из OPC UA»
    store.write("holding", 0, [0x3F80, 0x0000])
    pdu = await link.transact(1, bytes([3, 0, 0, 0, 2]), 6)
    assert pdu[2:6] == b"\x3F\x80\x00\x00"


async def test_master_write_rejected(link):
    store = link.runner.store
    store.write("holding", 10, [0x1111])

    # запись одного регистра (функция 6)
    pdu = await link.transact(1, bytes([6, 0, 10, 0, 0x22]), 2)
    assert pdu == bytes([0x86, 0x01])
    assert store.read("holding", 10, 1) == [0x1111]

    # запись нескольких регистров (функция 16)
    pdu = await link.transact(1, bytes([16, 0, 10, 0, 1, 2, 0x22, 0x22]), 2)
    assert pdu == bytes([0x90, 0x01])
    assert store.read("holding", 10, 1) == [0x1111]


async def test_wrong_unit_id_ignored(link):
    store = link.runner.store
    store.write("holding", 0, [42])
    link.writer.write(link.frame(9, bytes([3, 0, 0, 0, 1]), tid=5))
    await link.writer.drain()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(link.reader.readexactly(1), 0.6)
    # правильный адрес по-прежнему отвечает
    pdu = await link.transact(1, bytes([3, 0, 0, 0, 1]), 4)
    assert pdu[2:4] == b"\x00\x2A"


async def test_out_of_range_address_returns_exception(link):
    pdu = await link.transact(1, bytes([3, 0, 200, 0, 1]), 2)
    assert pdu == bytes([0x83, 0x02])  # ILLEGAL DATA ADDRESS


async def test_stop_releases_listener(link):
    await link.runner.stop()
    srv = await asyncio.start_server(lambda r, w: None, "127.0.0.1", link.runner.cfg.transport.port)
    srv.close()
    await srv.wait_closed()


@pytest.mark.parametrize("mode", ["rtu_tcp", "tcp"])
async def test_busy_port_reports_error(mode):
    hold = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    hold.bind(("127.0.0.1", 0))
    hold.listen(1)
    port = hold.getsockname()[1]
    runner = ModbusSlaveRunner(make_cfg(mode, port))
    try:
        with pytest.raises(ModbusSlaveError) as ei:
            await runner.start()
        msg = str(ei.value)
        assert "TCP" in msg and f"127.0.0.1:{port}" in msg
        assert runner.store is None
    finally:
        hold.close()
        await runner.stop()
