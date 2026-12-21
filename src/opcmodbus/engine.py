"""Движок-мост: подписки OPC UA -> вычисление значений -> регистры Modbus."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from asyncua import ua

from .config import AppConfig
from .mapping.allocator import validate_mappings
from .mapping.codec import CodecError, encode_engineering, encode_invalid
from .mapping.model import DataType, TagMapping
from .modbus.slave import ModbusSlaveError, ModbusSlaveRunner
from .opc.client import OpcSession, jsonable

log = logging.getLogger(__name__)

RECONNECT_DELAYS = (1, 2, 3, 5, 10, 15, 30)
VALUES_FLUSH_INTERVAL = 0.2
HEALTH_CHECK_INTERVAL = 3.0
_STATE_STATUSES = ("disabled", "unallocated", "conflict")


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .astimezone()
        .isoformat(timespec="milliseconds")
    )


def _short(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0][:300]


@dataclass
class TagState:
    uid: str
    # waiting | good | uncertain | bad | error | stale | disabled | unallocated | conflict | stopped
    status: str = "waiting"
    accepted: bool = False
    raw: Any = None
    value: Any = None
    registers: list[int] | None = None
    error: str | None = None
    updated: float | None = None
    source_ts: str | None = None

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "status": self.status,
            "accepted": self.accepted,
            "raw": self.raw,
            "value": self.value,
            "registers": self.registers,
            "error": self.error,
            "updated": _iso(self.updated),
            "source_ts": self.source_ts,
        }


def _status_quality(status) -> tuple[str, str]:
    """Вернуть (good|uncertain|bad, имя статуса) для StatusCode OPC UA."""
    if status is None:
        return "good", "Good"
    name = getattr(status, "name", None) or str(status)
    is_good = getattr(status, "is_good", None)
    if callable(is_good) and is_good():
        return "good", name
    is_uncertain = getattr(status, "is_uncertain", None)
    if callable(is_uncertain) and is_uncertain():
        return "uncertain", name
    value = getattr(status, "value", None)
    if isinstance(value, int):
        severity = value & 0xC0000000
        if severity == 0x00000000:
            return "good", name
        if severity == 0x40000000:
            return "uncertain", name
        return "bad", name
    if str(name).lower().startswith("uncertain"):
        return "uncertain", name
    return "bad", name


class _SubscriptionHandler:
    def __init__(self, engine: "BridgeEngine"):
        self.engine = engine

    async def datachange_notification(self, node, val, data):
        try:
            nid = node.nodeid.to_string()
            dv = data.monitored_item.Value
            status = getattr(dv, "StatusCode", None)
            quality, status_name = _status_quality(status)
            src_ts = getattr(dv, "SourceTimestamp", None)
            self.engine.on_opc_value(
                nid,
                val,
                quality == "good",
                status_name,
                src_ts.isoformat() if src_ts else None,
                quality=quality,
            )
        except Exception:
            log.exception("Ошибка обработки уведомления OPC UA")

    async def status_change_notification(self, status):
        self.engine.on_subscription_status(status)


class BridgeEngine:
    """Управляет жизненным циклом шлюза: Modbus RTU slave + подписки OPC UA."""

    def __init__(
        self,
        config: AppConfig,
        *,
        cert_dir: Path | None = None,
        slave_factory: Callable[[AppConfig], Any] | None = None,
        on_event: Callable[[dict], None] | None = None,
    ):
        self.config = config.model_copy(deep=True)
        self.cert_dir = Path(cert_dir) if cert_dir else None
        self._slave_factory = slave_factory or (lambda cfg: ModbusSlaveRunner(cfg))
        self.on_event = on_event

        self.state = "stopped"  # stopped | starting | running | error
        self.opc_status = "disconnected"  # disconnected | connecting | connected | error
        self.modbus_status = "stopped"  # stopped | starting | running | error
        self.opc_error: str | None = None
        self.last_error: str | None = None
        self.started_at: float | None = None

        self.tag_states: dict[str, TagState] = {}
        self._active: list[TagMapping] = []
        self._mapping_by_id: dict[str, TagMapping] = {}
        self._node_map: dict[str, list[TagMapping]] = {}
        self._blocked: dict[str, str] = {}

        self._lock = asyncio.Lock()
        self._run_task: asyncio.Task | None = None
        self._flush_task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._slave = None
        self._store = None
        self._session: OpcSession | None = None
        self._client = None
        self._subscription = None
        self._dirty: set[str] = set()
        self._handler = _SubscriptionHandler(self)

        self._prepare_states_locked("stopped")

    # ------------------------------------------------------------------ утилиты

    @staticmethod
    def _opc_signature(cfg: AppConfig) -> tuple[str, str]:
        return cfg.opc.model_dump_json(), cfg.opc.password

    @staticmethod
    def _io_signature(cfg: AppConfig) -> tuple[str, str, str]:
        return (
            cfg.transport.model_dump_json(),
            cfg.serial.model_dump_json(),
            cfg.slave.model_dump_json(),
        )

    @staticmethod
    def _modbus_destination(cfg: AppConfig) -> str:
        t = cfg.transport
        if t.mode == "rtu":
            return f"{cfg.serial.port} (RTU)"
        title = "RTU over TCP" if t.mode == "rtu_tcp" else "Modbus TCP"
        return f"{t.endpoint} ({title})"

    def _emit(self, type_: str, data: Any) -> None:
        cb = self.on_event
        if cb is None:
            return
        try:
            cb({"type": type_, "data": data})
        except Exception:
            log.exception("Ошибка обработчика событий движка")

    def _emit_status(self) -> None:
        self._emit("status", self.status())

    def _mark_dirty(self, uid: str) -> None:
        self._dirty.add(uid)

    def status(self) -> dict:
        cfg = self.config
        return {
            "state": self.state,
            "quality_mode": cfg.quality_mode,
            "opc": self.opc_status,
            "modbus": self.modbus_status,
            "last_error": self.last_error,
            "opc_error": self.opc_error,
            "endpoint": cfg.opc.endpoint,
            "transport": cfg.transport.mode,
            "tcp_host": cfg.transport.host,
            "tcp_port": cfg.transport.port,
            "serial_port": cfg.serial.port,
            "unit_id": cfg.slave.unit_id,
            "baudrate": cfg.serial.baudrate,
            "holding_size": cfg.slave.holding_size,
            "input_size": cfg.slave.input_size,
            "started_at": _iso(self.started_at),
            "uptime": int(time.time() - self.started_at) if self.started_at else 0,
            "mapped_nodes": len(self._node_map),
            "active_tags": len(self._active),
            "tags": len(cfg.register_map),
        }

    def values_snapshot(self) -> dict[str, dict]:
        return {uid: st.to_dict() for uid, st in self.tag_states.items()}

    def registers(self, area: str, start: int, count: int) -> list[int]:
        if self._store is None:
            raise RuntimeError("Шлюз не запущен — регистры недоступны")
        return self._store.read(area, start, count)

    # ------------------------------------------------------- подготовка состояний

    def _prepare_states_locked(self, active_status: str, keep: dict[str, TagState] | None = None) -> None:
        """Пересобрать список активных тегов, node_map и состояния тегов.

        keep — прежние состояния (для горячей перезагрузки карты): данные
        переносятся по совпадающим id, статус активных тегов — active_status.
        """
        cfg = self.config
        issues = validate_mappings(
            cfg.register_map, cfg.slave.holding_size, cfg.slave.input_size
        )
        blocked: dict[str, str] = {}
        for it in issues:
            if it.level == "error" and it.mapping_id:
                blocked.setdefault(it.mapping_id, it.message)
        self._blocked = blocked
        self._mapping_by_id = {m.id: m for m in cfg.register_map}
        self._active = [
            m
            for m in cfg.register_map
            if m.enabled and m.address is not None and m.id not in blocked
        ]
        self._node_map = {}
        for m in self._active:
            self._node_map.setdefault(m.node_id, []).append(m)

        states: dict[str, TagState] = {}
        for m in cfg.register_map:
            prev = keep.get(m.id) if keep else None
            st = TagState(uid=m.id)
            if prev is not None:
                st.raw = prev.raw
                st.value = prev.value
                st.source_ts = prev.source_ts
                st.updated = prev.updated
                st.registers = prev.registers
                st.error = prev.error
            if not m.enabled:
                st.status = "disabled"
            elif m.address is None:
                st.status = "unallocated"
            elif m.id in blocked:
                st.status = "conflict"
                st.error = blocked[m.id]
            else:
                st.status = active_status
            states[m.id] = st
        self.tag_states = states

    # ------------------------------------------------------------ запуск/останов

    async def start(self) -> None:
        async with self._lock:
            await self._start_locked()

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def restart(self) -> None:
        async with self._lock:
            await self._stop_locked()
            await self._start_locked()

    async def apply_config(self, new_cfg: AppConfig) -> None:
        """Применить новую конфигурацию: перезапуск или горячая перезагрузка карты."""
        new_cfg = new_cfg.model_copy(deep=True)
        async with self._lock:
            old = self.config
            critical = (
                self._opc_signature(old) != self._opc_signature(new_cfg)
                or self._io_signature(old) != self._io_signature(new_cfg)
                or old.quality_mode != new_cfg.quality_mode
            )
            self.config = new_cfg
            if self.state == "running":
                if critical:
                    log.info("Изменены параметры подключения/порта — перезапуск шлюза")
                    await self._stop_locked()
                    await self._start_locked()
                else:
                    await self._reload_map_locked()
            elif self.state == "error" and critical:
                await self._start_locked()
            else:
                self._prepare_states_locked("stopped")
                self._emit_status()
                self._dirty = set(self.tag_states)
                self._flush_now()

    async def _start_locked(self) -> None:
        if self.state == "running":
            return
        self.last_error = None
        self.opc_error = None
        self.state = "starting"
        self.modbus_status = "starting"
        self.opc_status = "disconnected"
        self._emit_status()

        slave = None
        try:
            if not self.config.opc.endpoint.strip():
                raise ValueError("Не задан адрес OPC UA сервера")
            slave = self._slave_factory(self.config)
            await slave.start()
            if getattr(slave, "store", None) is None:
                raise ModbusSlaveError("хранилище регистров не создано")
        except asyncio.CancelledError:
            if slave is not None:
                with suppress(Exception):
                    await slave.stop()
            self.state = "stopped"
            self.modbus_status = "stopped"
            raise
        except Exception as exc:
            msg = str(exc) or type(exc).__name__
            if slave is not None:
                with suppress(Exception):
                    await slave.stop()
            self.state = "error"
            self.modbus_status = "error"
            self.last_error = msg
            self._prepare_states_locked("stopped")
            self._emit_status()
            log.error("Запуск шлюза не удался: %s", msg)
            return

        self._slave = slave
        self._store = slave.store
        self.modbus_status = "running"
        self._prepare_states_locked("waiting")
        self._apply_initial_defaults()
        self._stop_event = asyncio.Event()
        self.state = "running"
        self.opc_status = "connecting"
        self.started_at = time.time()
        self._run_task = asyncio.create_task(self._supervisor(), name="opc-supervisor")
        self._flush_task = asyncio.create_task(self._flush_loop(), name="values-flush")
        self._dirty = set(self.tag_states)
        self._emit_status()
        self._flush_now()
        log.info(
            "Шлюз запущен: OPC UA %s -> %s, slave %d (HR %d / IR %d, тегов %d)",
            self.config.opc.endpoint, self._modbus_destination(self.config),
            self.config.slave.unit_id,
            self.config.slave.holding_size, self.config.slave.input_size, len(self._active),
        )

    async def _stop_locked(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        run_task, flush_task = self._run_task, self._flush_task
        self._run_task = None
        self._flush_task = None
        if run_task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(run_task), timeout=5.0)
            except asyncio.TimeoutError:
                run_task.cancel()
                with suppress(BaseException):
                    await run_task
            except asyncio.CancelledError:
                run_task.cancel()
                with suppress(BaseException):
                    await run_task
            except Exception:
                pass
        if flush_task is not None:
            flush_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await flush_task

        self._subscription = None
        self._client = None
        session, self._session = self._session, None
        if session is not None:
            with suppress(Exception):
                await session.disconnect()
        slave, self._slave = self._slave, None
        self._store = None
        if slave is not None:
            with suppress(Exception):
                await slave.stop()

        was_running = self.state == "running"
        self._stop_event = None
        self.state = "stopped"
        self.opc_status = "disconnected"
        self.modbus_status = "stopped"
        self.started_at = None
        self._prepare_states_locked("stopped")
        self._emit_status()
        if was_running:
            self._dirty = set(self.tag_states)
            self._flush_now()
            log.info("Шлюз остановлен")

    # ------------------------------------------------------- значения и регистры

    def _encode_value(self, m: TagMapping, val: Any) -> tuple[list[int], Any]:
        """Значение OPC -> (регистры, отображаемое значение). Может бросить CodecError."""
        if val is None:
            raise CodecError("нет значения")
        if m.datatype is DataType.bool:
            regs = encode_engineering(val, m.datatype, m.word_order, m.length)
            return regs, bool(regs[0])
        if m.datatype is DataType.string:
            regs = encode_engineering(val, m.datatype, m.word_order, m.length)
            if isinstance(val, (bytes, bytearray)):
                shown = bytes(val).decode("utf-8", errors="replace")
            else:
                shown = str(val)
            return regs, shown
        try:
            num = float(val)
        except (TypeError, ValueError) as exc:
            raise CodecError(f"значение {val!r} не является числом") from exc
        if not math.isfinite(num):
            raise CodecError(f"нечисловое значение ({num})")
        regs = encode_engineering(
            num, m.datatype, m.word_order, m.length, gain=m.gain, offset=m.offset
        )
        return regs, num * m.gain + m.offset

    def _quality_accepted(self, quality: str) -> bool:
        if quality == "good":
            return True
        if quality == "uncertain":
            return self.config.quality_mode == "good_or_uncertain"
        return False

    def _write_invalid(self, m: TagMapping, st: TagState) -> None:
        """Записать в регистры тега маркер недостоверного значения."""
        st.accepted = False
        if self._store is None:
            return
        try:
            regs = encode_invalid(m.datatype, m.word_order, m.length)
            self._store.write(m.area.value, m.address, regs)
            st.registers = list(regs)
        except (IndexError, ValueError, CodecError) as exc:
            log.warning("Тег «%s»: не удалось записать маркер недостоверности: %s", m.title, exc)

    def _apply_initial_defaults(self) -> None:
        for m in self._active:
            st = self.tag_states.get(m.id)
            if st is not None:
                self._write_invalid(m, st)

    def _apply_error(self, m: TagMapping, st: TagState, message: str, status: str) -> None:
        st.status = status
        st.error = message
        st.updated = time.time()
        self._write_invalid(m, st)
        self._mark_dirty(m.id)

    def on_opc_value(
        self,
        node_id: str,
        val: Any,
        good: bool = True,
        status_name: str = "Good",
        source_ts: str | None = None,
        *,
        quality: str | None = None,
    ) -> None:
        """Обработка уведомления об изменении значения (вызывается из подписки)."""
        if self._store is None:
            return
        mappings = self._node_map.get(node_id)
        if not mappings:
            return
        if quality is None:
            if good:
                quality = "good"
            elif str(status_name).lower().startswith("uncertain"):
                quality = "uncertain"
            else:
                quality = "bad"
        raw = jsonable(val)
        for m in mappings:
            st = self.tag_states.get(m.id)
            if st is None:
                continue
            st.raw = raw
            st.source_ts = source_ts
            if not self._quality_accepted(quality):
                status = "uncertain" if quality == "uncertain" else "bad"
                self._apply_error(m, st, f"качество OPC UA: {status_name}", status)
                continue
            try:
                regs, value = self._encode_value(m, val)
            except CodecError as exc:
                self._apply_error(m, st, str(exc), "error")
                continue
            # Зона нечувствительности (deadband) — в инженерных единицах после масштаба
            if (
                m.deadband > 0
                and st.accepted
                and st.value is not None
                and m.datatype not in (DataType.bool, DataType.string)
                and isinstance(value, (int, float))
                and isinstance(st.value, (int, float))
                and abs(float(value) - float(st.value)) < m.deadband
            ):
                st.status = "good" if quality == "good" else "uncertain"
                st.error = None
                self._mark_dirty(m.id)  # raw/время обновлены, регистры не меняем
                continue
            try:
                self._store.write(m.area.value, m.address, regs)
            except (IndexError, ValueError) as exc:
                self._apply_error(m, st, f"ошибка записи регистров: {exc}", "error")
                continue
            st.status = "good" if quality == "good" else "uncertain"
            st.accepted = True
            st.value = value
            st.registers = regs
            st.error = None
            st.updated = time.time()
            self._mark_dirty(m.id)

    def on_subscription_status(self, status) -> None:
        try:
            sc = getattr(status, "Status", None) or getattr(status, "StatusCode", None)
            name = getattr(sc, "name", None) or str(status)
            log.warning("OPC UA: изменение статуса подписки: %s", name)
        except Exception:
            log.exception("Ошибка обработки статуса подписки")

    # ------------------------------------------------------------- супервизор OPC

    async def _supervisor(self) -> None:
        stop_event = self._stop_event
        assert stop_event is not None
        attempt = 0
        while not stop_event.is_set():
            cfg = self.config
            session: OpcSession | None = None
            try:
                self.opc_status = "connecting"
                self.opc_error = None
                self._emit_status()
                session = OpcSession(cfg.opc, self.cert_dir)
                client = await session.connect()
                self._session = session
                self._client = client
                await self._subscribe_locked(client)
                self.opc_status = "connected"
                self.opc_error = None
                attempt = 0
                if (self.last_error or "").startswith("OPC UA"):
                    self.last_error = None
                self._emit_status()
                log.info(
                    "Подключено к OPC UA: %s (узлов в подписке: %d)",
                    cfg.opc.endpoint, len(self._node_map),
                )
                while not stop_event.is_set():
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=HEALTH_CHECK_INTERVAL)
                        break
                    except asyncio.TimeoutError:
                        pass
                    try:
                        await asyncio.wait_for(
                            client.check_connection(), timeout=max(2.0, cfg.opc.timeout)
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        raise ConnectionError(
                            f"потеряна связь с сервером: {_short(exc)}"
                        ) from exc
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if stop_event.is_set():
                    break
                msg = _short(exc)
                self.opc_error = msg
                self.last_error = f"OPC UA: {msg}"
                self.opc_status = "error"
                log.warning("OPC UA (%s): %s", cfg.opc.endpoint, msg)
                self._mark_connection_lost()
                self._emit_status()
            finally:
                self._subscription = None
                self._client = None
                self._session = None
                if session is not None:
                    with suppress(Exception):
                        await session.disconnect()

            if stop_event.is_set():
                break
            delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
            attempt += 1
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def _mark_connection_lost(self) -> None:
        for m in self._active:
            st = self.tag_states.get(m.id)
            if st is not None and st.status in ("good", "uncertain"):
                st.status = "stale"
                st.error = "потеряна связь с OPC UA"
                self._write_invalid(m, st)
                self._mark_dirty(st.uid)

    async def _drop_subscription_locked(self) -> None:
        old, self._subscription = self._subscription, None
        if old is not None:
            with suppress(Exception):
                await old.delete()

    async def _subscribe_locked(self, client) -> None:
        await self._drop_subscription_locked()
        node_ids = [nid for nid, maps in self._node_map.items() if maps]
        if not node_ids:
            return
        cfg = self.config
        timeout = max(2.0, cfg.opc.timeout)
        sub = await asyncio.wait_for(
            client.create_subscription(cfg.opc.publishing_interval, self._handler),
            timeout,
        )
        try:
            handles = await asyncio.wait_for(
                sub.subscribe_data_change(
                    [client.get_node(n) for n in node_ids],
                    queuesize=cfg.opc.queue_size,
                    sampling_interval=cfg.opc.sampling_interval,
                    monitoring=ua.MonitoringMode.Reporting,
                ),
                timeout * 2,
            )
        except Exception:
            with suppress(Exception):
                await sub.delete()
            raise
        self._subscription = sub
        self._process_subscribe_result(node_ids, handles)

    def _process_subscribe_result(self, node_ids: list[str], handles) -> None:
        results = handles if isinstance(handles, list) else [handles]
        for i, h in enumerate(results):
            if isinstance(h, ua.StatusCode):
                nid = node_ids[i] if i < len(node_ids) else None
                if nid is None:
                    continue
                log.warning("OPC UA: узел %s не подписан: %s", nid, h.name)
                for m in self._node_map.get(nid, []):
                    st = self.tag_states.get(m.id)
                    if st is not None and st.status == "waiting":
                        self._apply_error(m, st, f"подписка отклонена: {h.name}", "error")

    # ------------------------------------------------- горячая перезагрузка карты

    async def _reload_map_locked(self) -> None:
        old_states = self.tag_states
        store = self._store
        client = self._client
        can_resubscribe = self.opc_status == "connected" and client is not None

        await self._drop_subscription_locked()
        try:
            if store is not None:
                store.clear()
        except Exception as exc:  # pragma: no cover - защита
            log.warning("Не удалось очистить регистры: %s", exc)

        self._prepare_states_locked("waiting", keep=old_states)
        for m in self._active:
            st = self.tag_states[m.id]
            prev = old_states.get(m.id)
            accepted_prev = prev is not None and (
                prev.status == "good"
                or (prev.status == "uncertain" and self._quality_accepted("uncertain"))
            )
            if not accepted_prev:
                if prev is not None and prev.status in ("bad", "uncertain", "error"):
                    st.status, st.error = prev.status, prev.error
                self._write_invalid(m, st)
                continue
            st.raw, st.value = prev.raw, prev.value
            st.source_ts, st.updated = prev.source_ts, prev.updated
            try:
                regs, value = self._encode_value(m, prev.raw if prev.raw is not None else prev.value)
                store.write(m.area.value, m.address, regs)
                st.registers, st.value = regs, value
                st.status = "good" if prev.status == "good" else "uncertain"
                st.accepted, st.error = True, None
            except (CodecError, IndexError, ValueError) as exc:
                self._apply_error(m, st, str(exc), "error")

        if can_resubscribe:
            try:
                await self._subscribe_locked(client)
            except Exception as exc:
                log.warning("Не удалось пересоздать подписку OPC UA: %s", _short(exc))
                session, self._session = self._session, None
                self._client = None
                self._subscription = None
                if session is not None:
                    with suppress(Exception):
                        await session.disconnect()
                self.opc_status = "connecting"
                self.opc_error = None

        self._dirty = set(self.tag_states)
        self._emit_status()
        self._flush_now()

    # ---------------------------------------------------------- пакетная отправка

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(VALUES_FLUSH_INTERVAL)
            self._flush_now()

    def _flush_now(self) -> None:
        if not self._dirty:
            return
        uids = list(self._dirty)
        self._dirty.clear()
        data: dict[str, dict] = {}
        for uid in uids:
            st = self.tag_states.get(uid)
            if st is not None:
                data[uid] = st.to_dict()
        if data:
            self._emit("values", data)
