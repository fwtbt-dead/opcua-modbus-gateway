"""Интеграция с OPC UA: обнаружение, обзор, чтение на тестовом сервере asyncua."""

from __future__ import annotations

import pytest

from opcmodbus.config import OpcConfig
from opcmodbus.opc.client import OpcSession
from opcmodbus.opc.discovery import (
    DiscoveryError,
    discover_host,
    expand_targets,
    probe_endpoint,
    scan_network,
)


async def test_probe_endpoint(opc_server):
    info = await probe_endpoint(opc_server["url"])
    assert info.application_name
    assert info.application_uri
    assert info.endpoints, "должны вернуться endpoint'ы"
    assert any(
        ep.security_policy == "None" and ep.security_mode == "None"
        for ep in info.endpoints
    )
    assert any("Anonymous" in ep.user_tokens for ep in info.endpoints)


async def test_probe_normalizes_bare_host(opc_server):
    info = await probe_endpoint(f"127.0.0.1:{opc_server['port']}")
    assert info.endpoints


async def test_probe_dead_endpoint_raises():
    from tests.conftest import free_port

    with pytest.raises(DiscoveryError):
        await probe_endpoint(f"opc.tcp://127.0.0.1:{free_port()}", timeout=1.0)


async def test_discover_host(opc_server):
    servers, error = await discover_host(opc_server["host"], opc_server["port"], timeout=3.0)
    assert error is None
    assert len(servers) == 1
    srv = servers[0]
    assert srv.application_name
    urls = {ep.url for ep in srv.endpoints}
    assert opc_server["url"] in urls


async def test_discover_host_no_server():
    from tests.conftest import free_port

    servers, error = await discover_host("127.0.0.1", free_port(), timeout=0.5)
    assert servers == []
    assert error is None


async def test_scan_network_single_host(opc_server):
    res = await scan_network(opc_server["host"], port=opc_server["port"], timeout=2.0)
    assert res.scanned == 1
    assert len(res.found) == 1
    assert res.open_hosts == [f"127.0.0.1:{opc_server['port']}"]


async def test_scan_network_by_url(opc_server):
    res = await scan_network(opc_server["url"], timeout=3.0)
    assert len(res.found) == 1


class TestExpandTargets:
    def test_single(self):
        assert expand_targets("192.168.1.10") == ["192.168.1.10"]
        assert expand_targets("plc-host") == ["plc-host"]

    def test_cidr(self):
        assert expand_targets("192.168.1.0/30") == ["192.168.1.1", "192.168.1.2"]

    def test_range(self):
        assert expand_targets("10.0.0.10-12") == ["10.0.0.10", "10.0.0.11", "10.0.0.12"]

    def test_slash_32(self):
        assert expand_targets("10.0.0.5/32") == ["10.0.0.5"]

    def test_too_big_network(self):
        with pytest.raises(ValueError, match="Слишком большая сеть"):
            expand_targets("10.0.0.0/8")

    @pytest.mark.parametrize("bad", ["", "10.0.0.300", "10.0.0.5-2", "10.0.0.1/99"])
    def test_invalid(self, bad):
        with pytest.raises(ValueError):
            expand_targets(bad)


class TestOpcSession:
    async def test_browse_tree(self, opc_server):
        session = OpcSession(OpcConfig(endpoint=opc_server["url"], timeout=5.0))
        await session.connect()
        try:
            roots = await session.browse(None)
            folders = [c for c in roots if c["name"] == "Line1"]
            assert len(folders) == 1
            folder = folders[0]
            assert folder["expandable"] is True
            assert folder["node_class"] == "Object"

            children = await session.browse(folder["node_id"])
            by_name = {c["name"]: c for c in children}
            assert by_name["Temperature"]["suggested"] == "float"
            assert by_name["Temperature"]["opc_type"] == "Float"
            assert by_name["Counter"]["suggested"] == "int16"
            assert by_name["Running"]["suggested"] == "bool"
            assert by_name["Label"]["suggested"] == "string"
            assert by_name["Temperature"]["writable"] is True
            assert by_name["Temperature"]["expandable"] is False
            # node_id из дерева пригоден для чтения
            assert by_name["Temperature"]["node_id"] == opc_server["temp"].nodeid.to_string()
        finally:
            await session.disconnect()

    async def test_read_values(self, opc_server):
        session = OpcSession(OpcConfig(endpoint=opc_server["url"], timeout=5.0))
        await session.connect()
        try:
            ids = [
                opc_server["temp"].nodeid.to_string(),
                opc_server["counter"].nodeid.to_string(),
                opc_server["running"].nodeid.to_string(),
                opc_server["label"].nodeid.to_string(),
                "ns=99;s=DoesNotExist",
            ]
            vals = await session.read_values(ids)
            t = vals[ids[0]]
            assert t["good"] is True and t["value"] == 12.5
            assert t["opc_type"] == "Float"
            assert vals[ids[1]]["value"] == 7
            assert vals[ids[2]]["value"] is True
            assert vals[ids[3]]["value"] == "AB"
            bad = vals[ids[4]]
            assert bad["good"] is False
            assert bad["error"]
        finally:
            await session.disconnect()

    async def test_server_info(self, opc_server):
        session = OpcSession(OpcConfig(endpoint=opc_server["url"], timeout=5.0))
        client = await session.connect()
        try:
            info = await session.read_server_info()
            assert any("opcmodbus:test" in ns for ns in info["namespaces"])
            # тестовый сервер asyncua отдаёт State=0 (Running)
            assert info["server_status"] in ("Running", "RUNNING", "0")
            assert info["server_time"]
            await client.check_connection()  # не бросает исключение
        finally:
            await session.disconnect()

    async def test_connect_failure(self):
        from tests.conftest import free_port

        session = OpcSession(OpcConfig(endpoint=f"opc.tcp://127.0.0.1:{free_port()}", timeout=1.0))
        with pytest.raises(Exception):
            await session.connect()
        await session.disconnect()
