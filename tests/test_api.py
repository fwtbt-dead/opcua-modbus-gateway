"""Тесты REST API и WebSocket шлюза."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from asyncua import ua
from fastapi.testclient import TestClient

from opcmodbus.config import AppConfig, ConfigStore
from opcmodbus.gateway import Gateway
from opcmodbus.mapping.codec import encode_engineering
from opcmodbus.mapping.model import Area, DataType, TagMapping, WordOrder
from opcmodbus.modbus.slave import MemoryStore
from opcmodbus.web.app import create_app
from tests.conftest import wait_until


class FakeSlave:
    instances: list["FakeSlave"] = []

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.store = MemoryStore(cfg.slave.holding_size, cfg.slave.input_size)
        self.started = False
        FakeSlave.instances.append(self)

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False


def make_gateway(tmp_path, mappings=None, **overrides) -> Gateway:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig()
    cfg.general.autostart = False
    cfg.opc.endpoint = "opc.tcp://127.0.0.1:1"
    cfg.opc.timeout = 0.5
    if mappings:
        cfg.register_map = mappings
    for section, values in overrides.items():
        target = getattr(cfg, section)
        for k, v in values.items():
            setattr(target, k, v)
    ConfigStore(cfg_path).save(cfg)
    FakeSlave.instances.clear()
    return Gateway(cfg_path, slave_factory=FakeSlave)


@pytest.fixture
async def api(tmp_path):
    gw = make_gateway(tmp_path)
    app = create_app(gw)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield gw, client, app


async def test_status_and_meta(api):
    gw, client, app = api
    r = await client.get("/api/status")
    assert r.status_code == 200
    data = r.json()
    assert data["engine"]["state"] == "stopped"
    assert data["engine"]["opc"] == "disconnected"
    assert data["config"]["general"]["autostart"] is False
    assert data["map"]["mappings"] == []
    assert data["version"]
    assert data["paths"]["config"] == str(gw.config_path)

    r = await client.get("/api/meta")
    meta = r.json()
    assert "Basic256Sha256" in meta["security_policies"]
    assert {"holding", "input"} == {a["value"] for a in meta["areas"]}
    assert "CDAB" in meta["word_orders"]
    assert len(meta["datatypes"]) == 10


async def test_config_partial_update_and_password(api):
    gw, client, app = api
    # 1. Частичное обновление: меняем только serial, остальное сохраняется
    r = await client.put("/api/config", json={"serial": {"port": "COM7", "baudrate": 19200}})
    assert r.status_code == 200, r.text
    assert r.json()["engine"]["serial_port"] == "COM7"
    cfg = (await client.get("/api/config")).json()
    assert cfg["serial"]["port"] == "COM7" and cfg["serial"]["baudrate"] == 19200
    assert cfg["opc"]["endpoint"] == "opc.tcp://127.0.0.1:1"
    assert cfg["slave"]["unit_id"] == 1
    on_disk = json.loads(gw.config_path.read_text(encoding="utf-8"))
    assert on_disk["serial"]["port"] == "COM7"

    # 2. Установка пароля: в файл не попадает открытым текстом
    r = await client.put("/api/config", json={"opc": {"username": "operator", "password": "TopSecret!"}})
    assert r.status_code == 200, r.text
    text = gw.config_path.read_text(encoding="utf-8")
    assert "TopSecret!" not in text
    cfg = (await client.get("/api/config")).json()
    assert cfg["opc"]["password_set"] is True
    assert "password" not in cfg["opc"]
    assert gw.store.config.opc.password == "TopSecret!"
    assert gw.engine.config.opc.password == "TopSecret!"

    # 3. Обновление других полей без пароля — пароль сохраняется
    r = await client.put("/api/config", json={"opc": {"endpoint": "opc.tcp://127.0.0.1:4841", "publishing_interval": 500}})
    assert r.status_code == 200
    assert gw.store.config.opc.password == "TopSecret!"
    assert gw.store.config.opc.username == "operator"
    assert gw.store.config.opc.endpoint == "opc.tcp://127.0.0.1:4841"
    assert gw.store.config.opc.publishing_interval == 500

    # 4. Пустая строка очищает пароль; пустой username тоже
    r = await client.put("/api/config", json={"opc": {"password": ""}})
    assert r.status_code == 200
    assert gw.store.config.opc.password == ""
    assert (await client.get("/api/config")).json()["opc"]["password_set"] is False


async def test_config_validation_errors(api):
    gw, client, app = api
    r = await client.put("/api/config", json={"serial": {"baudrate": -5}})
    assert r.status_code == 422
    assert "baudrate" in r.json()["detail"]
    r = await client.put("/api/config", json={"slave": {"unit_id": 300}})
    assert r.status_code == 422
    r = await client.put("/api/config", json={"opc": {"security_policy": "Basic256Sha256", "security_mode": "None"}})
    assert r.status_code == 422
    assert "режим" in r.json()["detail"].lower()
    # неверные данные не сохранились
    assert gw.store.config.serial.baudrate == 9600
    assert gw.store.config.slave.unit_id == 1


async def test_quality_mode_config_update(api):
    gw, client, app = api
    assert (await client.get("/api/config")).json()["quality_mode"] == "good_only"
    r = await client.put("/api/config", json={"quality_mode": "good_or_uncertain"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["config"]["quality_mode"] == "good_or_uncertain"
    assert body["engine"]["quality_mode"] == "good_or_uncertain"
    assert gw.store.config.quality_mode == "good_or_uncertain"
    assert gw.engine.config.quality_mode == "good_or_uncertain"
    on_disk = json.loads(gw.config_path.read_text(encoding="utf-8"))
    assert on_disk["quality_mode"] == "good_or_uncertain"

    r = await client.put("/api/config", json={"quality_mode": "bad_mode"})
    assert r.status_code == 422
    assert gw.store.config.quality_mode == "good_or_uncertain"


async def test_transport_config_and_status(api):
    gw, client, app = api
    r = await client.put(
        "/api/config",
        json={"transport": {"mode": "rtu_tcp", "host": "127.0.0.1", "port": 5020}},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["config"]["transport"] == {
        "mode": "rtu_tcp", "host": "127.0.0.1", "port": 5020,
    }
    eng = body["engine"]
    assert eng["transport"] == "rtu_tcp"
    assert eng["tcp_host"] == "127.0.0.1" and eng["tcp_port"] == 5020
    # старые поля статуса сохранены для совместимости
    assert eng["serial_port"] == "COM1" and eng["baudrate"] == 9600
    on_disk = json.loads(gw.config_path.read_text(encoding="utf-8"))
    assert on_disk["transport"]["mode"] == "rtu_tcp"
    assert on_disk["transport"]["port"] == 5020

    # частичное обновление: меняется только порт, режим и адрес сохраняются
    r = await client.put("/api/config", json={"transport": {"port": 1502}})
    assert r.status_code == 200, r.text
    assert gw.store.config.transport.mode == "rtu_tcp"
    assert gw.store.config.transport.host == "127.0.0.1"
    assert gw.store.config.transport.port == 1502
    assert r.json()["engine"]["tcp_port"] == 1502

    # неверные значения отклоняются, конфигурация не меняется
    for bad in (
        {"mode": "udp"},
        {"mode": "Modbus TCP"},
        {"host": "   "},
        {"port": 0},
        {"port": 65536},
        {"port": "abc"},
    ):
        r = await client.put("/api/config", json={"transport": bad})
        assert r.status_code == 422, (bad, r.text)
    assert gw.store.config.transport.mode == "rtu_tcp"
    assert gw.store.config.transport.port == 1502

    # переключение на Modbus TCP
    r = await client.put("/api/config", json={"transport": {"mode": "tcp"}})
    assert r.status_code == 200, r.text
    assert r.json()["engine"]["transport"] == "tcp"
    assert gw.store.config.transport.host == "127.0.0.1"


async def test_web_change_reports_restart(api):
    gw, client, app = api
    r = await client.put("/api/config", json={"web": {"port": 9090}})
    assert r.status_code == 200
    assert r.json()["restart_required"] is True
    assert "перезапуск" in r.json()["message"].lower() or "перезапуска" in r.json()["message"].lower()
    r = await client.put("/api/config", json={"general": {"log_level": "DEBUG"}})
    assert r.json()["restart_required"] is False
    assert gw.store.config.general.log_level == "DEBUG"


async def test_map_crud_auto_import_export(api):
    gw, client, app = api
    r = await client.get("/api/map")
    assert r.json()["mappings"] == []

    # Некорректная запись → 422
    r = await client.put("/api/map", json={"mappings": [{"node_id": "ns=2;s=A", "address": 70000}]})
    assert r.status_code == 422

    mappings = [
        {"node_id": "ns=2;s=Temp", "name": "Температура", "datatype": "float", "area": "holding"},
        {"node_id": "ns=2;s=Count", "name": "Счётчик", "datatype": "int16", "area": "holding", "address": 2},
        {"node_id": "ns=2;s=Run", "name": "Работа", "datatype": "bool", "area": "input"},
    ]
    r = await client.put("/api/map", json={"mappings": mappings})
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["map"]["mappings"]) == 3
    # temp без адреса → предупреждение
    issues = data["map"]["issues"]
    assert any(i["level"] == "warning" and "Температура" in i["message"] for i in issues)

    # Авторазмещение (перепаковка) — адреса расставляются по порядку
    r = await client.post("/api/map/auto", json={"repack": True, "align": True})
    assert r.status_code == 200, r.text
    mp = r.json()["map"]
    addrs = [m["address"] for m in mp["mappings"]]
    assert addrs == [0, 2, 0]  # temp(2 рег) → 0, count → 2, input run → 0
    assert mp["issues"] == []
    assert mp["stats"]["holding"]["used"] == 3 and mp["stats"]["holding"]["tags"] == 2
    assert mp["stats"]["input"]["used"] == 1

    # Авторазмещение с передачей несохранённых записей
    r = await client.post(
        "/api/map/auto",
        json={
            "repack": True,
            "align": True,
            "mappings": [
                {"node_id": "ns=2;s=A", "datatype": "double"},
                {"node_id": "ns=2;s=B", "datatype": "int16"},
                {"node_id": "ns=2;s=C", "datatype": "double"},
            ],
        },
    )
    assert r.status_code == 200
    assert [m["address"] for m in r.json()["map"]["mappings"]] == [0, 4, 8]

    # Дублирующиеся id заменяются на уникальные
    dup = [
        {"id": "same", "node_id": "ns=2;s=A", "datatype": "int16", "address": 0},
        {"id": "same", "node_id": "ns=2;s=B", "datatype": "int16", "address": 1},
    ]
    r = await client.put("/api/map", json={"mappings": dup})
    ids = [m["id"] for m in r.json()["map"]["mappings"]]
    assert len(set(ids)) == 2

    # Конфликт адресов отражается в issues
    conflict = [
        {"node_id": "ns=2;s=A", "datatype": "float", "address": 0},
        {"node_id": "ns=2;s=B", "datatype": "int16", "address": 1},
        {"node_id": "ns=2;s=C", "datatype": "int16", "address": 10},
    ]
    r = await client.put("/api/map", json={"mappings": conflict})
    mp = r.json()["map"]
    assert sum(1 for i in mp["issues"] if i["level"] == "error") == 2
    assert mp["stats"]["holding"]["used"] == 4

    # Импорт CSV: возвращает записи и ошибки, не сохраняет
    before = len(gw.store.config.register_map)
    csv_text = (
        "node_id;name;datatype;area;address;gain\n"
        '"ns=2;s=X";X;float;holding;100;0.1\n'
        ";Bad;int16;holding;5;\n"
    )
    r = await client.post("/api/map/import", json={"csv": csv_text})
    body = r.json()
    assert len(body["mappings"]) == 1 and body["mappings"][0]["address"] == 100
    assert body["mappings"][0]["gain"] == 0.1
    assert len(body["errors"]) == 1
    assert len(gw.store.config.register_map) == before

    # Экспорт CSV и XLSX
    r = await client.get("/api/map/export?format=csv")
    assert r.status_code == 200
    assert r.text.startswith("\ufeff")
    assert "attachment" in r.headers["content-disposition"]
    assert "ns=2;s=A" in r.text
    r = await client.get("/api/map/export?format=xlsx")
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    r = await client.get("/api/map/export?format=exe")
    assert r.status_code == 422


async def test_serial_ports_and_registers(api):
    gw, client, app = api
    r = await client.get("/api/serial/ports")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["ports"], list)
    assert body["current"] == "COM1"

    r = await client.get("/api/registers?area=holding&start=0&count=8")
    body = r.json()
    assert body["available"] is False and body["values"] is None

    # Запуск движка с фейковым slave (OPC недоступен — это не мешает Modbus)
    r = await client.post("/api/engine/start")
    assert r.status_code == 200
    assert r.json()["engine"]["state"] == "running"
    assert r.json()["engine"]["modbus"] == "running"

    r = await client.get("/api/registers?area=holding&start=0&count=4")
    body = r.json()
    assert body["available"] is True and body["values"] == [0, 0, 0, 0]

    slave = FakeSlave.instances[-1]
    slave.store.write("holding", 5, [0x1234, 0xABCD])
    r = await client.get("/api/registers?area=holding&start=5&count=2")
    assert r.json()["values"] == [0x1234, 0xABCD]
    # запрос за границу области обрезается
    cfg = gw.store.config
    r = await client.get(f"/api/registers?area=input&start={cfg.slave.input_size - 2}&count=10")
    body = r.json()
    assert body["count"] == 2 and body["values"] == [0, 0]
    r = await client.get(f"/api/registers?area=input&start={cfg.slave.input_size}&count=5")
    assert r.json()["count"] == 0 and r.json()["values"] == []
    r = await client.get("/api/registers?area=coils")
    assert r.status_code == 400
    r = await client.get("/api/registers?area=holding&count=500")
    assert r.status_code == 422

    r = await client.post("/api/engine/stop")
    assert r.json()["engine"]["state"] == "stopped"
    assert FakeSlave.instances[-1].started is False
    r = await client.get("/api/registers")
    assert r.json()["available"] is False

    r = await client.post("/api/engine/start")
    r = await client.post("/api/engine/restart")
    assert r.json()["engine"]["state"] == "running"
    assert len(FakeSlave.instances) == 3
    await client.post("/api/engine/stop")


async def test_websocket_events(tmp_path):
    gw = make_gateway(
        tmp_path,
        mappings=[
            TagMapping(node_id="ns=2;s=X", datatype=DataType.int16, area=Area.holding, address=0)
        ],
    )
    app = create_app(gw)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert snap["data"]["engine"]["state"] == "stopped"
            assert snap["data"]["config"]["opc"]["endpoint"] == "opc.tcp://127.0.0.1:1"

            r = client.post("/api/engine/start")
            assert r.json()["engine"]["state"] == "running"

            seen: list[dict] = []
            for _ in range(20):
                msg = ws.receive_json()
                seen.append(msg)
                if msg["type"] == "values" and any(
                    v["status"] == "waiting" for v in msg["data"].values()
                ):
                    break
            types = [m["type"] for m in seen]
            assert "status" in types
            assert any(
                m["type"] == "status" and m["data"]["state"] == "running" for m in seen
            )
            client.post("/api/engine/stop")
            # после остановки приходит статус stopped
            for _ in range(30):
                msg = ws.receive_json()
                if msg["type"] == "status" and msg["data"]["state"] == "stopped":
                    break
            else:
                pytest.fail("не дождались события stopped")


async def test_index_page_served(tmp_path):
    gw = make_gateway(tmp_path)
    app = create_app(gw)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.get("/")
            assert r.status_code == 200
            assert "text/html" in r.headers["content-type"]
            assert "<html" in r.text.lower()
            page = r.text
            for asset in ("app.js", "app-opc.js", "app-map.js", "app-monitor.js", "style.css"):
                assert asset in page
                r = await client.get(f"/static/{asset}")
                assert r.status_code == 200
            for element_id in ("modbus-transport", "serial-settings", "tcp-settings", "tcp-host", "tcp-port"):
                assert f'id="{element_id}"' in page
            for mode in ('value="rtu"', 'value="rtu_tcp"', 'value="tcp"'):
                assert mode in page
            r = await client.get("/favicon.ico")
            assert r.status_code == 200
            assert "svg" in r.headers["content-type"]


# ---------------------------------------------------------- интеграция с OPC UA


async def _configured_api(tmp_path, opc_url: str):
    gw = make_gateway(tmp_path, opc={"endpoint": opc_url, "timeout": 5.0})
    gw.store.config.opc.publishing_interval = 100
    gw.store.config.opc.sampling_interval = 50
    gw.store.config.slave.holding_size = 50
    gw.store.config.slave.input_size = 20
    gw.store.save(gw.store.config)
    gw.engine.config = gw.store.config.model_copy(deep=True)
    app = create_app(gw)
    return gw, app


async def test_opc_probe_endpoints_test_browse_read(tmp_path, opc_server):
    gw, app = await _configured_api(tmp_path, opc_server["url"])
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.post("/api/discovery/probe", json={"target": opc_server["url"]})
            assert r.status_code == 200, r.text
            srv = r.json()["server"]
            assert srv["endpoints"]
            assert any(e["security_policy"] == "None" for e in srv["endpoints"])

            r = await client.post(
                "/api/discovery/probe", json={"target": f"127.0.0.1:{opc_server['port']}"}
            )
            assert r.status_code == 200

            r = await client.post("/api/discovery/scan", json={"target": "127.0.0.1", "port": opc_server["port"], "timeout": 2.0})
            assert r.status_code == 200, r.text
            assert len(r.json()["found"]) == 1

            r = await client.post("/api/discovery/scan", json={"target": "10.0.0.0/8"})
            assert r.status_code == 400
            r = await client.post("/api/discovery/probe", json={"target": "10.0.0.300"})
            assert r.status_code == 400 or r.status_code == 502

            r = await client.post("/api/opc/endpoints", json={"target": opc_server["url"]})
            assert r.status_code == 200
            assert any(e["url"] == opc_server["url"] for e in r.json()["endpoints"])

            # Тест соединения без сохранения настроек
            r = await client.post("/api/opc/test", json={"endpoint": opc_server["url"], "timeout": 5.0})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["info"]["endpoint"] == opc_server["url"]
            assert body["info"]["server_time"]
            assert any(i["name"] == "Line1" and i["expandable"] for i in body["root"])

            r = await client.post("/api/opc/test", json={"endpoint": "opc.tcp://127.0.0.1:1", "timeout": 0.5})
            assert r.status_code == 502

            # Обзор дерева и чтение через сохранённые настройки
            r = await client.post("/api/opc/browse", json={"node_id": None})
            assert r.status_code == 200, r.text
            folder = next(i for i in r.json()["items"] if i["name"] == "Line1")
            r = await client.post("/api/opc/browse", json={"node_id": folder["node_id"]})
            items = {i["name"]: i for i in r.json()["items"]}
            assert items["Temperature"]["suggested"] == "float"
            assert items["Temperature"]["node_id"] == opc_server["temp"].nodeid.to_string()

            temp_id = items["Temperature"]["node_id"]
            r = await client.post("/api/opc/read", json={"node_ids": [temp_id, items["Counter"]["node_id"]]})
            assert r.status_code == 200
            vals = r.json()["values"]
            assert vals[temp_id]["value"] == 12.5 and vals[temp_id]["good"] is True
            assert vals[items["Counter"]["node_id"]]["value"] == 7

            # Обзор с переопределением соединения (несохранённые настройки)
            r = await client.post(
                "/api/opc/browse",
                json={"node_id": None, "connection": {"endpoint": opc_server["url"], "timeout": 5.0}},
            )
            assert r.status_code == 200


async def test_end_to_end_config_to_registers(tmp_path, opc_server):
    gw, app = await _configured_api(tmp_path, opc_server["url"])
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # настраиваем OPC и карту через API (как это делает UI)
            r = await client.put(
                "/api/config",
                json={"opc": {"endpoint": opc_server["url"], "timeout": 5.0, "publishing_interval": 100, "sampling_interval": 50}},
            )
            assert r.status_code == 200, r.text
            temp_id = opc_server["temp"].nodeid.to_string()
            counter_id = opc_server["counter"].nodeid.to_string()
            r = await client.put(
                "/api/map",
                json={
                    "mappings": [
                        {"node_id": temp_id, "name": "Температура", "datatype": "float", "word_order": "CDAB", "area": "holding", "address": 0},
                        {"node_id": counter_id, "name": "Счётчик", "datatype": "int16", "area": "input", "address": 0},
                    ]
                },
            )
            assert r.status_code == 200, r.text
            map_by_node = {m["node_id"]: m["id"] for m in r.json()["map"]["mappings"]}

            r = await client.post("/api/engine/start")
            assert r.json()["engine"]["state"] == "running"

            assert await wait_until(lambda: gw.engine.opc_status == "connected", timeout=8)
            assert await wait_until(
                lambda: all(st.status == "good" for st in gw.engine.tag_states.values()), timeout=8
            )

            expected = encode_engineering(12.5, DataType.float, WordOrder.CDAB)
            r = await client.get("/api/registers?area=holding&start=0&count=2")
            assert r.json()["values"] == expected
            r = await client.get("/api/registers?area=input&start=0&count=1")
            assert r.json()["values"] == [7]

            # изменение на OPC UA сервере → регистры меняются
            await opc_server["temp"].write_value(33.25, ua.VariantType.Float)
            expected2 = encode_engineering(33.25, DataType.float, WordOrder.CDAB)
            got = None
            deadline = asyncio.get_running_loop().time() + 8
            while asyncio.get_running_loop().time() < deadline:
                r = await client.get("/api/registers?area=holding&start=0&count=2")
                got = r.json()["values"]
                if got == expected2:
                    break
                await asyncio.sleep(0.1)
            assert got == expected2

            # статус содержит значения тегов (ключ — id записи карты)
            status = (await client.get("/api/status")).json()
            vals = status["values"]
            temp_uid = map_by_node[temp_id]
            assert vals[temp_uid]["status"] == "good"
            assert vals[temp_uid]["value"] == pytest.approx(33.25)
            assert vals[temp_uid]["raw"] == pytest.approx(33.25)
            assert len(vals) == 2

            # остановка
            r = await client.post("/api/engine/stop")
            assert r.json()["engine"]["state"] == "stopped"
