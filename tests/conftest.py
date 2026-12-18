"""Общие фикстуры: тестовый OPC UA сервер (asyncua) и вспомогательные функции."""

from __future__ import annotations

import asyncio
import socket

import pytest
from asyncua import Server, ua


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_until(predicate, timeout: float = 8.0, interval: float = 0.05) -> bool:
    """Ждать выполнения условия (опрос с интервалом). Возвращает True/False."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


@pytest.fixture
async def opc_server():
    """OPC UA сервер с папкой Line1 и четырьмя изменяемыми переменными."""
    port = free_port()
    server = Server()
    await server.init()
    url = f"opc.tcp://127.0.0.1:{port}/test/"
    server.set_endpoint(url)
    server.set_server_name("OPC UA Test Server")
    idx = await server.register_namespace("urn:opcmodbus:test")
    objects = server.get_objects_node()
    folder = await objects.add_object(idx, "Line1")
    temp = await folder.add_variable(idx, "Temperature", 12.5, ua.VariantType.Float)
    counter = await folder.add_variable(idx, "Counter", 7, ua.VariantType.Int16)
    running = await folder.add_variable(idx, "Running", True, ua.VariantType.Boolean)
    label = await folder.add_variable(idx, "Label", "AB", ua.VariantType.String)
    for var in (temp, counter, running, label):
        await var.set_writable()
    await server.start()
    try:
        yield {
            "url": url,
            "host": "127.0.0.1",
            "port": port,
            "ns": idx,
            "folder": folder,
            "temp": temp,
            "counter": counter,
            "running": running,
            "label": label,
        }
    finally:
        await server.stop()
