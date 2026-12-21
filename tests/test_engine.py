"""Интеграционные тесты движка: OPC UA сервер -> подписки -> регистры Modbus."""

from __future__ import annotations

import asyncio

import pytest
from asyncua import ua

from opcmodbus.config import AppConfig
from opcmodbus.engine import BridgeEngine
from opcmodbus.mapping.codec import encode_engineering, encode_invalid
from opcmodbus.mapping.model import Area, DataType, OnError, TagMapping, WordOrder
from opcmodbus.modbus.slave import MemoryStore, ModbusSlaveError
from tests.conftest import free_port, wait_until


class FakeSlave:
    """Тестовый «Modbus slave»: только хранилище регистров в памяти."""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.store = MemoryStore(cfg.slave.holding_size, cfg.slave.input_size)
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False


class FailingSlave:
    def __init__(self, cfg: AppConfig):
        self.store = None

    async def start(self) -> None:
        raise ModbusSlaveError("COM-порт COM9 не открыт: нет такого файла")

    async def stop(self) -> None:
        pass


def build_cfg(opc_server) -> tuple[AppConfig, dict[str, str]]:
    ids = {
        k: opc_server[k].nodeid.to_string()
        for k in ("temp", "counter", "running", "label")
    }
    cfg = AppConfig()
    cfg.opc.endpoint = opc_server["url"]
    cfg.opc.timeout = 5.0
    cfg.opc.publishing_interval = 100
    cfg.opc.sampling_interval = 50
    cfg.slave.holding_size = 100
    cfg.slave.input_size = 50
    cfg.register_map = [
        TagMapping(
            node_id=ids["temp"], name="Температура", area=Area.holding, address=0,
            datatype=DataType.float, word_order=WordOrder.CDAB, on_error=OnError.hold_last,
        ),
        TagMapping(
            node_id=ids["counter"], name="Счётчик", area=Area.holding, address=2,
            datatype=DataType.int16,
        ),
        TagMapping(
            node_id=ids["running"], name="Работа", area=Area.holding, address=3,
            datatype=DataType.bool,
        ),
        TagMapping(
            node_id=ids["label"], name="Метка", area=Area.input, address=10,
            datatype=DataType.string, length=3,
        ),
        TagMapping(
            node_id="ns=99;s=Missing", name="Нет узла", area=Area.input, address=0,
            datatype=DataType.int16, on_error=OnError.constant, error_value=-123,
        ),
    ]
    return cfg, ids


async def start_engine(cfg: AppConfig):
    slaves: list[FakeSlave] = []
    events: list[dict] = []

    def factory(c: AppConfig):
        s = FakeSlave(c)
        slaves.append(s)
        return s

    engine = BridgeEngine(cfg, slave_factory=factory, on_event=events.append)
    await engine.start()
    return engine, slaves, events


def good(engine: BridgeEngine, cfg: AppConfig, count: int = 4) -> bool:
    return all(engine.tag_states[m.id].status == "good" for m in cfg.register_map[:count])


async def test_full_pipeline(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert engine.state == "running" and engine.modbus_status == "running"
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store

        # начальные значения из OPC UA оказались в нужных регистрах
        holding = st.read("holding", 0, 4)
        assert holding[0:2] == encode_engineering(12.5, DataType.float, WordOrder.CDAB)
        assert holding[2] == 7
        assert holding[3] == 1
        assert st.read("input", 10, 3) == [0x4142, 0x0000, 0x0000]

        # несуществующий узел: ошибка подписки и маркер недостоверности int16 (0x7FFF) в IR[0]
        m_missing = cfg.register_map[4]
        assert await wait_until(lambda: engine.tag_states[m_missing.id].status == "error")
        assert st.read("input", 0, 1) == [0x7FFF]
        assert "подписка отклонена" in engine.tag_states[m_missing.id].error

        # статус и значения транслируются в события для UI
        assert any(e["type"] == "status" and e["data"]["state"] == "running" for e in events)
        assert any(e["type"] == "values" and cfg.register_map[0].id in e["data"] for e in events)
        status = engine.status()
        assert status["opc"] == "connected"
        assert status["active_tags"] == 5 and status["mapped_nodes"] == 5
        assert engine.registers("holding", 0, 2) == holding[0:2]

        # изменение значений в OPC UA доходит до регистров
        await opc_server["temp"].write_value(20.0, ua.VariantType.Float)
        assert await wait_until(
            lambda: st.read("holding", 0, 2)
            == encode_engineering(20.0, DataType.float, WordOrder.CDAB)
        )
        ts = engine.tag_states[cfg.register_map[0].id]
        assert ts.status == "good" and ts.value == pytest.approx(20.0) and ts.raw == 20.0
        assert ts.updated is not None

        await opc_server["counter"].write_value(-5, ua.VariantType.Int16)
        assert await wait_until(lambda: st.read("holding", 2, 1) == [0xFFFB])

        await opc_server["running"].write_value(False, ua.VariantType.Boolean)
        assert await wait_until(lambda: st.read("holding", 3, 1) == [0])

        await opc_server["label"].write_value("XYZ!", ua.VariantType.String)
        assert await wait_until(
            lambda: st.read("input", 10, 3) == [0x5859, 0x5A21, 0x0000]
        )
    finally:
        await engine.stop()


async def test_nan_writes_sentinel(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store
        uid = cfg.register_map[0].id

        await opc_server["temp"].write_value(ua.Variant(float("nan"), ua.VariantType.Float))
        assert await wait_until(lambda: engine.tag_states[uid].status == "error")
        sentinel = encode_invalid(DataType.float, WordOrder.CDAB)
        assert engine.tag_states[uid].registers == sentinel
        assert engine.tag_states[uid].accepted is False
        assert st.read("holding", 0, 2) == sentinel
        assert "nan" in (engine.tag_states[uid].error or "").lower()

        # хорошее значение восстанавливает статус и регистры
        await opc_server["temp"].write_value(21.0, ua.VariantType.Float)
        assert await wait_until(lambda: engine.tag_states[uid].status == "good")
        assert engine.tag_states[uid].accepted is True
        assert st.read("holding", 0, 2) == encode_engineering(21.0, DataType.float, WordOrder.CDAB)
    finally:
        await engine.stop()


async def test_deadband(opc_server):
    cfg, ids = build_cfg(opc_server)
    cfg.register_map[0].deadband = 1.0
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store
        uid = cfg.register_map[0].id
        initial = encode_engineering(12.5, DataType.float, WordOrder.CDAB)

        await opc_server["temp"].write_value(13.0, ua.VariantType.Float)  # 0.5 < 1.0
        assert await wait_until(lambda: engine.tag_states[uid].raw == 13.0)
        await asyncio.sleep(0.3)
        assert st.read("holding", 0, 2) == initial
        assert engine.tag_states[uid].status == "good"

        await opc_server["temp"].write_value(14.5, ua.VariantType.Float)  # 2.0 >= 1.0
        assert await wait_until(
            lambda: st.read("holding", 0, 2)
            == encode_engineering(14.5, DataType.float, WordOrder.CDAB)
        )
    finally:
        await engine.stop()


async def test_global_invalid_policy_overrides_per_tag_on_error(opc_server):
    cfg, ids = build_cfg(opc_server)
    cfg.register_map[1].on_error = OnError.constant
    cfg.register_map[1].error_value = -123  # старые per-tag поля игнорируются
    cfg.register_map[2].on_error = OnError.zero
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store
        m_counter, m_running = cfg.register_map[1], cfg.register_map[2]
        assert st.read("holding", 2, 2) == [7, 1]

        # ошибка кодирования (строка вместо числа) → маркер int16 0x7FFF, не error_value
        engine.on_opc_value(ids["counter"], "not-a-number", True)
        assert engine.tag_states[m_counter.id].status == "error"
        assert st.read("holding", 2, 1) == [0x7FFF]

        # плохое качество → маркер bool 0xFFFF, не zero
        engine.on_opc_value(ids["running"], True, False, "BadSensorFailure")
        st_r = engine.tag_states[m_running.id]
        assert st_r.status == "bad" and "BadSensorFailure" in st_r.error
        assert st_r.accepted is False
        assert st.read("holding", 3, 1) == [0xFFFF]

        # хорошие значения с сервера восстанавливают регистры
        await opc_server["counter"].write_value(9, ua.VariantType.Int16)
        await opc_server["running"].write_value(False, ua.VariantType.Boolean)
        assert await wait_until(lambda: st.read("holding", 2, 2) == [9, 0])
        assert engine.tag_states[m_counter.id].status == "good"
        assert engine.tag_states[m_running.id].status == "good"
        await opc_server["running"].write_value(True, ua.VariantType.Boolean)
        assert await wait_until(lambda: st.read("holding", 3, 1) == [1])
    finally:
        await engine.stop()


async def test_quality_mode_good_only_and_good_or_uncertain(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store
        tm = cfg.register_map[0]
        uid = tm.id

        # good_only: Uncertain не принимается → маркер float +Inf (CDAB)
        engine.on_opc_value(ids["temp"], 55.0, False, "Uncertain")
        ts = engine.tag_states[uid]
        assert ts.status == "uncertain" and ts.accepted is False
        assert st.read("holding", 0, 2) == encode_invalid(DataType.float, WordOrder.CDAB)

        # Good восстанавливает обычное значение
        engine.on_opc_value(ids["temp"], 20.0, True, "Good")
        assert ts.status == "good" and ts.accepted is True
        assert st.read("holding", 0, 2) == encode_engineering(20.0, DataType.float, WordOrder.CDAB)

        # переключение глобального режима перезапускает движок
        cfg2 = cfg.model_copy(deep=True)
        cfg2.quality_mode = "good_or_uncertain"
        await engine.apply_config(cfg2)
        assert len(slaves) == 2
        assert await wait_until(
            lambda: engine.opc_status == "connected" and good(engine, cfg2), timeout=8
        )
        st2 = slaves[-1].store

        # good_or_uncertain: Uncertain принимается и пишется значение
        engine.on_opc_value(ids["temp"], 55.0, False, "Uncertain", quality="uncertain")
        ts = engine.tag_states[uid]
        assert ts.status == "uncertain" and ts.accepted is True
        assert st2.read("holding", 0, 2) == encode_engineering(55.0, DataType.float, WordOrder.CDAB)

        # Bad всё равно даёт маркер
        engine.on_opc_value(ids["temp"], 99.0, False, "BadSensorFailure", quality="bad")
        assert ts.status == "bad" and ts.accepted is False
        assert st2.read("holding", 0, 2) == encode_invalid(DataType.float, WordOrder.CDAB)

        engine.on_opc_value(ids["temp"], 21.0, True, "Good", quality="good")
        assert ts.status == "good" and ts.accepted is True
        assert st2.read("holding", 0, 2) == encode_engineering(21.0, DataType.float, WordOrder.CDAB)
    finally:
        await engine.stop()


async def test_connection_loss_writes_sentinels(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        st = slaves[-1].store
        engine._mark_connection_lost()
        ts_float = engine.tag_states[cfg.register_map[0].id]
        ts_int = engine.tag_states[cfg.register_map[1].id]
        assert ts_float.status == "stale" and ts_float.accepted is False
        assert ts_int.status == "stale" and ts_int.accepted is False
        assert st.read("holding", 0, 2) == encode_invalid(DataType.float, WordOrder.CDAB)
        assert st.read("holding", 2, 1) == [0x7FFF]
    finally:
        await engine.stop()


async def test_hot_reload_map(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        old_slave = slaves[-1]
        st = old_slave.store

        cfg2 = cfg.model_copy(deep=True)
        tm, cm, rm, lm, mm = cfg2.register_map
        tm.address = 20
        tm.word_order = WordOrder.ABCD
        tm.gain = 2.0
        cm.address = 30
        cfg2.register_map = [tm, cm, mm]  # running и label удалены из карты

        await engine.apply_config(cfg2)
        # slave не перезапускался, подписка пересоздана без разрыва сессии
        assert len(slaves) == 1 and slaves[-1] is old_slave
        assert engine.opc_status == "connected"
        assert len(engine.tag_states) == 3

        # старые адреса очищены
        assert st.read("holding", 0, 4) == [0, 0, 0, 0]
        assert st.read("input", 10, 3) == [0, 0, 0]
        # значения пересчитаны (gain=2) и лежат по новым адресам
        assert await wait_until(
            lambda: st.read("holding", 20, 2)
            == encode_engineering(25.0, DataType.float, WordOrder.ABCD),
            timeout=5,
        )
        assert st.read("holding", 30, 1) == [7]
        assert st.read("input", 0, 1) == [0x7FFF]
        ts = engine.tag_states[tm.id]
        assert ts.status == "good" and ts.value == pytest.approx(25.0)

        # новые значения продолжают поступать по новым правилам
        await opc_server["temp"].write_value(10.0, ua.VariantType.Float)
        assert await wait_until(
            lambda: st.read("holding", 20, 2)
            == encode_engineering(20.0, DataType.float, WordOrder.ABCD)
        )
    finally:
        await engine.stop()


async def test_connection_param_change_restarts(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        first = slaves[-1]
        cfg2 = cfg.model_copy(deep=True)
        cfg2.opc.publishing_interval = 200  # критичное изменение: перезапуск
        await engine.apply_config(cfg2)
        assert len(slaves) == 2 and slaves[-1] is not first
        assert first.started is False and slaves[-1].started is True
        assert await wait_until(
            lambda: engine.opc_status == "connected" and good(engine, cfg2), timeout=8
        )
        assert slaves[-1].store.read("holding", 2, 1) == [7]
    finally:
        await engine.stop()


async def test_stop_and_restart(opc_server):
    cfg, ids = build_cfg(opc_server)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: engine.opc_status == "connected" and good(engine, cfg))
        await engine.stop()
        assert engine.state == "stopped"
        assert engine.opc_status == "disconnected" and engine.modbus_status == "stopped"
        assert slaves[-1].started is False
        assert engine.status()["uptime"] == 0
        assert all(
            st.status in ("stopped", "unallocated", "disabled", "conflict")
            for st in engine.tag_states.values()
        )
        with pytest.raises(RuntimeError):
            engine.registers("holding", 0, 1)

        # повторный запуск после остановки
        await engine.start()
        assert await wait_until(
            lambda: engine.opc_status == "connected" and good(engine, cfg), timeout=8
        )
        assert slaves[-1].started is True
        assert slaves[-1].store.read("holding", 2, 1) == [7]
    finally:
        await engine.stop()


async def test_slave_start_failure():
    cfg = AppConfig()
    cfg.opc.endpoint = "opc.tcp://127.0.0.1:1"
    cfg.register_map = [
        TagMapping(node_id="ns=2;s=A", area=Area.holding, address=0, datatype=DataType.int16)
    ]
    events: list[dict] = []
    engine = BridgeEngine(cfg, slave_factory=FailingSlave, on_event=events.append)
    await engine.start()
    assert engine.state == "error" and engine.modbus_status == "error"
    assert engine.opc_status == "disconnected"
    assert "COM9" in (engine.last_error or "")
    assert events[-1]["type"] == "status" and events[-1]["data"]["state"] == "error"
    await engine.stop()
    assert engine.state == "stopped"


async def test_conflicting_map_blocks_only_bad_tags(opc_server):
    cfg, ids = build_cfg(opc_server)
    cfg.register_map[2].address = 2  # running (addr 2) пересекается с counter (addr 2)
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(
            lambda: engine.tag_states[cfg.register_map[0].id].status == "good"
            and engine.tag_states[cfg.register_map[3].id].status == "good"
        )
        assert engine.tag_states[cfg.register_map[1].id].status == "conflict"
        assert engine.tag_states[cfg.register_map[2].id].status == "conflict"
        st = slaves[-1].store
        assert st.read("holding", 2, 1) == [0]  # конфликтующие теги не пишут
        assert engine.status()["active_tags"] == 3
    finally:
        await engine.stop()


async def test_opc_unavailable_keeps_modbus_running():
    cfg = AppConfig()
    cfg.opc.endpoint = f"opc.tcp://127.0.0.1:{free_port()}"
    cfg.opc.timeout = 0.5
    cfg.register_map = [
        TagMapping(node_id="ns=2;s=X", area=Area.holding, address=0, datatype=DataType.int16)
    ]
    engine, slaves, events = await start_engine(cfg)
    try:
        assert engine.state == "running" and engine.modbus_status == "running"
        assert await wait_until(lambda: engine.opc_status == "error", timeout=8)
        assert engine.opc_error
        assert engine.tag_states[cfg.register_map[0].id].status == "waiting"
        assert slaves[-1].started is True
        assert slaves[-1].store.read("holding", 0, 1) == [0x7FFF]
        assert any(
            e["type"] == "status" and e["data"]["opc"] == "error" for e in events
        )
    finally:
        await engine.stop()


async def test_engine_does_not_mutate_caller_config(opc_server):
    cfg, ids = build_cfg(opc_server)
    snapshot = cfg.model_dump()
    engine, slaves, events = await start_engine(cfg)
    try:
        assert await wait_until(lambda: good(engine, cfg))
        assert cfg.model_dump() == snapshot
    finally:
        await engine.stop()
