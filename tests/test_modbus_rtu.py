"""Интеграционный тест Modbus RTU slave без железа.

pymodbus для сервера трактует порт вида ``socket://host:port`` как TCP-сервер,
работающий с RTU-фреймером (штатный способ тестирования без COM-порта).
Поэтому шлюз запускается с ``serial.port = "socket://127.0.0.1:<port>"``,
а тестовый мастер подключается к этому порту обычным TCP-сокетом и шлёт
сырые RTU-кадры.
"""

from __future__ import annotations

import asyncio
import socket
import struct
from contextlib import suppress

import pytest

from opcmodbus.config import AppConfig
from opcmodbus.modbus.slave import ModbusSlaveRunner


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def rtu(pdu: bytes) -> bytes:
    return pdu + struct.pack("<H", crc16(pdu))


def check_crc(frame: bytes) -> bytes:
    assert len(frame) >= 4
    body, crc = frame[:-2], frame[-2:]
    assert struct.unpack("<H", crc)[0] == crc16(body), "неверная CRC в ответе"
    return body


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def request(reader, writer, frame: bytes, expect_len: int, timeout: float = 3.0) -> bytes:
    writer.write(frame)
    await writer.drain()
    return await asyncio.wait_for(reader.readexactly(expect_len), timeout)


@pytest.fixture
async def rtu_link():
    port = free_port()
    cfg = AppConfig()
    cfg.serial.port = f"socket://127.0.0.1:{port}"
    cfg.slave.unit_id = 1
    cfg.slave.holding_size = 100
    cfg.slave.input_size = 50
    runner = ModbusSlaveRunner(cfg)
    await runner.start()
    master_reader, master_writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        yield runner, master_reader, master_writer
    finally:
        master_writer.close()
        with suppress(Exception):
            await master_writer.wait_closed()
        await runner.stop()


async def test_read_holding_registers(rtu_link):
    runner, reader, writer = rtu_link
    runner.store.write("holding", 10, [0x1234, 0xABCD])
    resp = await request(reader, writer, rtu(bytes([1, 3, 0, 10, 0, 2])), 9)
    body = check_crc(resp)
    assert body == bytes([1, 3, 4, 0x12, 0x34, 0xAB, 0xCD])


async def test_read_input_registers(rtu_link):
    runner, reader, writer = rtu_link
    runner.store.write("input", 5, [7, 0xFFFF, 0])
    resp = await request(reader, writer, rtu(bytes([1, 4, 0, 5, 0, 3])), 11)
    body = check_crc(resp)
    assert body == bytes([1, 4, 6, 0, 7, 0xFF, 0xFF, 0, 0])


async def test_live_update_is_visible_to_master(rtu_link):
    runner, reader, writer = rtu_link
    runner.store.write("holding", 0, [0])
    resp = await request(reader, writer, rtu(bytes([1, 3, 0, 0, 0, 1])), 7)
    assert check_crc(resp)[3:5] == b"\x00\x00"
    # «пришло новое значение из OPC UA»
    runner.store.write("holding", 0, [0x3F80, 0x0000])
    resp = await request(reader, writer, rtu(bytes([1, 3, 0, 0, 0, 2])), 9)
    assert check_crc(resp)[3:7] == b"\x3F\x80\x00\x00"


async def test_master_write_rejected(rtu_link):
    runner, reader, writer = rtu_link
    runner.store.write("holding", 10, [0x1111])
    # попытка записи одного регистра (функция 6)
    resp = await request(reader, writer, rtu(bytes([1, 6, 0, 10, 0, 0x22])), 5)
    body = check_crc(resp)
    assert body[1] == 0x86  # fc | 0x80
    assert body[2] == 0x01  # ILLEGAL FUNCTION
    assert runner.store.read("holding", 10, 1) == [0x1111]

    # попытка записи нескольких регистров (функция 16)
    req = rtu(bytes([1, 16, 0, 10, 0, 1, 2, 0x22, 0x22]))
    resp = await request(reader, writer, req, 5)
    body = check_crc(resp)
    assert body[1] == 0x90 and body[2] == 0x01
    assert runner.store.read("holding", 10, 1) == [0x1111]


async def test_wrong_unit_id_ignored(rtu_link):
    runner, reader, writer = rtu_link
    runner.store.write("holding", 0, [42])
    writer.write(rtu(bytes([9, 3, 0, 0, 0, 1])))
    await writer.drain()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(reader.readexactly(1), 0.6)
    # правильный адрес по-прежнему отвечает
    resp = await request(reader, writer, rtu(bytes([1, 3, 0, 0, 0, 1])), 7)
    assert check_crc(resp)[3:5] == b"\x00\x2A"


async def test_out_of_range_address_returns_exception(rtu_link):
    runner, reader, writer = rtu_link
    resp = await request(reader, writer, rtu(bytes([1, 3, 0, 200, 0, 1])), 5)
    body = check_crc(resp)
    assert body[1] == 0x83
    assert body[2] == 0x02  # ILLEGAL DATA ADDRESS


async def test_stop_releases_listener(rtu_link):
    port = int(rtu_link[0].cfg.serial.port.rsplit(":", 1)[1])
    runner, reader, writer = rtu_link
    await runner.stop()
    # порт освобождён — можно снова занять его TCP-сервером
    srv = await asyncio.start_server(lambda r, w: None, "127.0.0.1", port)
    srv.close()
    await srv.wait_closed()
