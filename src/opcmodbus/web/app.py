"""Веб-интерфейс и REST/WebSocket API шлюза (FastAPI)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from .. import SERVICE_DISPLAY_NAME, __version__
from ..config import (
    SECURITY_MODES,
    SECURITY_POLICIES,
    AppConfig,
    OpcConfig,
)
from ..gateway import Gateway, map_payload
from ..mapping.allocator import auto_allocate
from ..mapping.model import Area, DataType, OnError, TagMapping, WordOrder
from ..mapping.table import mappings_from_csv, mappings_to_csv, mappings_to_xlsx
from ..opc.client import OpcSession
from ..opc.discovery import DiscoveryError, probe_endpoint, scan_network

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


# --------------------------------------------------------------------- утилиты


def _short(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0][:400]


def _validation_text(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()) if x != "body")
        msg = str(err.get("msg", "ошибка")).replace("Value error, ", "")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "Некорректные данные"


def _split_target(target: str, default_port: int = 4840) -> tuple[str, int]:
    """'host' | 'host:port' | 'url' -> (host_or_url, port)."""
    s = (target or "").strip()
    if not s:
        raise ValueError("Не задан адрес OPC UA сервера")
    if "://" in s:
        return s, default_port
    if "/" in s:
        return s, default_port
    if s.count(":") == 1:
        host, _, port_s = s.partition(":")
        if host and port_s.isdigit():
            port = int(port_s)
            if not (1 <= port <= 65535):
                raise ValueError("Порт должен быть в диапазоне 1..65535")
            return host, port
    return s, default_port


def _probe_url(target: str, default_port: int = 4840) -> str:
    s = (target or "").strip()
    if not s:
        raise ValueError("Не задан адрес OPC UA сервера")
    if "://" in s:
        return s
    if "/" in s:
        return "opc.tcp://" + s
    host, port = _split_target(s, default_port)
    if host.count(":") > 1 and not host.startswith("["):
        host = f"[{host}]"
    return f"opc.tcp://{host}:{port}"


def _port_number(device: str) -> tuple[int, str]:
    m = re.search(r"(\d+)$", device)
    return (int(m.group(1)) if m else 9999, device)


# ----------------------------------------------------------- модели запросов API


class ProbeRequest(BaseModel):
    target: str
    timeout: float = Field(default=3.0, ge=0.2, le=30.0)


class ScanRequest(BaseModel):
    target: str
    port: int | None = Field(default=None, ge=1, le=65535)
    timeout: float = Field(default=1.5, ge=0.2, le=10.0)


class OpcTestRequest(BaseModel):
    endpoint: str | None = None
    security_policy: str | None = None
    security_mode: str | None = None
    username: str | None = None
    password: str | None = None
    timeout: float | None = Field(default=None, ge=0.5, le=60.0)


class BrowseRequest(BaseModel):
    node_id: str | None = None
    connection: OpcTestRequest | None = None
    limit: int = Field(default=5000, ge=1, le=20000)


class ReadRequest(BaseModel):
    node_ids: list[str] = Field(default_factory=list, max_length=1000)
    connection: OpcTestRequest | None = None


class MapRequest(BaseModel):
    mappings: list[dict[str, Any]]


class AutoRequest(BaseModel):
    repack: bool = False
    align: bool = True
    start: int = Field(default=0, ge=0, le=65535)
    mappings: list[dict[str, Any]] | None = None


class ImportRequest(BaseModel):
    csv: str


# ------------------------------------------------------------------ приложение


def create_app(gateway: Gateway) -> FastAPI:
    gw = gateway

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        gw.loop = asyncio.get_running_loop()
        if gw.store.config.general.autostart:
            await gw.start_engine()
        try:
            yield
        finally:
            with suppress(Exception):
                await gw.stop_engine()

    app = FastAPI(
        title=SERVICE_DISPLAY_NAME,
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.gateway = gw

    # ---------------------------------------------------------------- статика

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        path = STATIC_DIR / "index.html"
        if not path.exists():
            raise HTTPException(500, "Файлы веб-интерфейса не найдены")
        return FileResponse(
            path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"}
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        path = STATIC_DIR / "favicon.svg"
        if path.exists():
            return FileResponse(path, media_type="image/svg+xml")
        return Response(status_code=204)

    # ----------------------------------------------------- статус и конфигурация

    @app.get("/api/status")
    async def get_status() -> dict:
        return gw.status_payload()

    @app.get("/api/meta")
    async def get_meta() -> dict:
        """Справочники для формы (без чувствительных данных)."""
        return {
            "version": __version__,
            "service_name": SERVICE_DISPLAY_NAME,
            "security_policies": SECURITY_POLICIES,
            "security_modes": SECURITY_MODES,
            "areas": [{"value": a.value, "title": a.title} for a in Area],
            "datatypes": [
                {
                    "value": dt.value,
                    "registers": TagMapping(node_id="x", datatype=dt, length=1).registers,
                }
                for dt in DataType
            ],
            "word_orders": [w.value for w in WordOrder],
            "on_error": [e.value for e in OnError],
            "paths": {
                "config": str(gw.config_path),
                "data": str(gw.data_dir),
                "logs": str(gw.log_dir),
                "certs": str(gw.cert_dir),
            },
            "platform": "windows" if __import__("os").name == "nt" else __import__("os").name,
        }

    @app.get("/api/config")
    async def get_config() -> dict:
        return gw.store.public_config()

    @app.put("/api/config")
    async def put_config(payload: dict = Body(...)) -> dict:
        cur = gw.store.config
        try:
            new_cfg = _merge_config(cur, payload)
        except HTTPException:
            raise
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_validation_text(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        web_changed = (new_cfg.web.host, new_cfg.web.port) != (cur.web.host, cur.web.port)
        await gw.save_and_apply(new_cfg)
        msg = "Настройки сохранены и применены"
        if web_changed:
            msg += (
                ". Новый адрес/порт веб-интерфейса начнёт действовать после перезапуска шлюза"
            )
        return {
            "ok": True,
            "message": msg,
            "config": gw.store.public_config(),
            "engine": gw.engine.status(),
            "restart_required": web_changed,
        }

    # ---------------------------------------------------------- управление движком

    @app.post("/api/engine/start")
    async def engine_start() -> dict:
        await gw.start_engine()
        return {"ok": True, "engine": gw.engine.status()}

    @app.post("/api/engine/stop")
    async def engine_stop() -> dict:
        await gw.stop_engine()
        return {"ok": True, "engine": gw.engine.status()}

    @app.post("/api/engine/restart")
    async def engine_restart() -> dict:
        await gw.restart_engine()
        return {"ok": True, "engine": gw.engine.status()}

    # ------------------------------------------------------------------ поиск OPC

    @app.post("/api/discovery/probe")
    async def discovery_probe(req: ProbeRequest) -> dict:
        try:
            url = _probe_url(req.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            info = await probe_endpoint(url, timeout=req.timeout)
        except DiscoveryError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"ok": True, "server": info.model_dump()}

    @app.post("/api/discovery/scan")
    async def discovery_scan(req: ScanRequest) -> dict:
        s = req.target.strip()
        if not s:
            raise HTTPException(status_code=400, detail="Не задан адрес для поиска")
        try:
            if "://" in s:
                res = await scan_network(s, timeout=max(req.timeout, 3.0))
            else:
                host, port = _split_target(s, req.port or 4840)
                res = await scan_network(host, port=port, timeout=req.timeout)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return res.model_dump()

    # -------------------------------------------------------------- работа с OPC

    def _opc_for(conn: OpcTestRequest | None) -> OpcConfig:
        cur = gw.store.config.opc
        if conn is None:
            return cur.model_copy(deep=True)
        data = cur.model_dump(mode="json")
        data.pop("password", None)
        data.pop("password_enc", None)
        for name in ("endpoint", "security_policy", "security_mode", "username", "timeout"):
            val = getattr(conn, name)
            if val is not None:
                data[name] = val
        try:
            cfg = OpcConfig.model_validate(data)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_validation_text(exc))
        cfg.password = conn.password if conn.password is not None else cur.password
        return cfg

    @app.post("/api/opc/endpoints")
    async def opc_endpoints(req: ProbeRequest) -> dict:
        try:
            url = _probe_url(req.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            info = await probe_endpoint(url, timeout=req.timeout)
        except DiscoveryError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"ok": True, "server": info.model_dump(), "endpoints": [e.model_dump() for e in info.endpoints]}

    @app.post("/api/opc/test")
    async def opc_test(req: OpcTestRequest) -> dict:
        opc = _opc_for(req)
        session = OpcSession(opc, gw.cert_dir)
        try:
            await session.connect()
            info = await session.read_server_info()
            root = await session.browse(None, limit=100)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Не удалось подключиться к {opc.endpoint}: {_short(exc)}",
            )
        finally:
            with suppress(Exception):
                await session.disconnect()
        return {"ok": True, "info": info, "root": root}

    @app.post("/api/opc/browse")
    async def opc_browse(req: BrowseRequest) -> dict:
        opc = _opc_for(req.connection)
        session = OpcSession(opc, gw.cert_dir)
        try:
            await session.connect()
            items = await session.browse(req.node_id or None, limit=req.limit)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Не удалось получить список узлов с {opc.endpoint}: {_short(exc)}",
            )
        finally:
            with suppress(Exception):
                await session.disconnect()
        return {"ok": True, "node_id": req.node_id, "items": items}

    @app.post("/api/opc/read")
    async def opc_read(req: ReadRequest) -> dict:
        if not req.node_ids:
            return {"ok": True, "values": {}}
        opc = _opc_for(req.connection)
        session = OpcSession(opc, gw.cert_dir)
        try:
            await session.connect()
            values = await session.read_values(req.node_ids[:1000])
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Не удалось прочитать значения с {opc.endpoint}: {_short(exc)}",
            )
        finally:
            with suppress(Exception):
                await session.disconnect()
        return {"ok": True, "values": values}

    # ------------------------------------------------------------ карта регистров

    @app.get("/api/map")
    async def get_map() -> dict:
        return map_payload(gw.store.config)

    def _validated_mappings(raw: list[dict[str, Any]]) -> list[TagMapping]:
        try:
            mappings = [TagMapping.model_validate(m) for m in raw]
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_validation_text(exc))
        seen: set[str] = set()
        for m in mappings:
            if m.id in seen:
                m.id = uuid.uuid4().hex[:12]
            seen.add(m.id)
        return mappings

    async def _commit_map(mappings: list[TagMapping]) -> dict:
        new_cfg = gw.store.config.model_copy(deep=True)
        new_cfg.register_map = mappings
        await gw.save_and_apply(new_cfg)
        return {"ok": True, "map": map_payload(gw.store.config), "engine": gw.engine.status()}

    @app.put("/api/map")
    async def put_map(req: MapRequest) -> dict:
        return await _commit_map(_validated_mappings(req.mappings))

    @app.post("/api/map/auto")
    async def map_auto(req: AutoRequest) -> dict:
        if req.mappings is not None:
            source = _validated_mappings(req.mappings)
        else:
            source = [m.model_copy(deep=True) for m in gw.store.config.register_map]
        cfg_now = gw.store.config
        allocated = auto_allocate(
            source,
            cfg_now.slave.holding_size,
            cfg_now.slave.input_size,
            repack=req.repack,
            align=req.align,
            start=req.start,
        )
        return await _commit_map(allocated)

    @app.post("/api/map/import")
    async def map_import(req: ImportRequest) -> dict:
        parsed, errors = mappings_from_csv(req.csv)
        return {
            "ok": True,
            "mappings": [m.model_dump(mode="json") for m in parsed],
            "errors": errors,
        }

    @app.get("/api/map/export")
    async def map_export(format: str = Query(default="csv", pattern="^(csv|xlsx)$")) -> Response:
        cfg = gw.store.config
        if format == "xlsx":
            data = mappings_to_xlsx(cfg.register_map)
            return Response(
                content=data,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="register_map.xlsx"'},
            )
        text = mappings_to_csv(cfg.register_map)
        return Response(
            content=text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="register_map.csv"'},
        )

    # ------------------------------------------------------------- порт и регистры

    @app.get("/api/serial/ports")
    async def serial_ports() -> dict:
        ports: list[dict] = []
        error: str | None = None
        try:
            from serial.tools import list_ports

            for p in sorted(list_ports.comports(), key=lambda p: _port_number(p.device)):
                ports.append(
                    {
                        "device": p.device,
                        "description": p.description or "",
                        "hwid": p.hwid or "",
                    }
                )
        except Exception as exc:  # pragma: no cover - зависит от окружения
            error = _short(exc)
            log.warning("Не удалось получить список COM-портов: %s", error)
        return {
            "ports": ports,
            "current": gw.store.config.serial.port,
            "virtual_hint": "socket://host:port",
            "error": error,
        }

    @app.get("/api/registers")
    async def get_registers(
        area: str = Query(default="holding"),
        start: int = Query(default=0, ge=0),
        count: int = Query(default=64, ge=1, le=125),
    ) -> dict:
        if area not in ("holding", "input"):
            raise HTTPException(status_code=400, detail="Область должна быть holding или input")
        cfg = gw.store.config
        size = cfg.slave.holding_size if area == "holding" else cfg.slave.input_size
        if start >= size:
            count = 0
        else:
            count = min(count, size - start)
        if gw.engine.state != "running":
            return {
                "area": area,
                "start": start,
                "count": count,
                "size": size,
                "available": False,
                "values": None,
            }
        values = gw.engine.registers(area, start, count) if count > 0 else []
        return {
            "area": area,
            "start": start,
            "count": count,
            "size": size,
            "available": True,
            "values": values,
        }

    # --------------------------------------------------------------- WebSocket

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        queue = gw.subscribe()
        sender: asyncio.Task | None = None
        try:
            await ws.send_json({"type": "snapshot", "data": gw.status_payload()})

            async def _sender() -> None:
                while True:
                    event = await queue.get()
                    await ws.send_json(event)

            sender = asyncio.create_task(_sender())
            while True:
                # Клиент может присылать {"type":"ping"}; входящие данные не обязательны
                await ws.receive_text()
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        except Exception as exc:
            log.debug("WebSocket закрыт: %s", exc)
        finally:
            gw.unsubscribe(queue)
            if sender is not None:
                sender.cancel()
                with suppress(BaseException):
                    await sender

    return app


def _merge_config(cur: AppConfig, payload: dict) -> AppConfig:
    """Частичное обновление конфигурации с сохранением пароля, если он не передан."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Ожидается JSON-объект")
    data = cur.model_dump(mode="json")
    data["opc"].pop("password", None)
    data["opc"].pop("password_enc", None)

    for section in ("opc", "transport", "serial", "slave", "web", "general"):
        patch = payload.get(section)
        if patch is None:
            continue
        if not isinstance(patch, dict):
            raise HTTPException(status_code=422, detail=f"Секция «{section}» должна быть объектом")
        for key, value in patch.items():
            if section == "opc" and key in ("password", "password_set", "password_enc"):
                continue
            if key in data[section]:
                data[section][key] = value

    if "register_map" in payload and payload["register_map"] is not None:
        if not isinstance(payload["register_map"], list):
            raise HTTPException(status_code=422, detail="register_map должен быть списком")
        data["register_map"] = payload["register_map"]

    if "quality_mode" in payload:
        data["quality_mode"] = payload["quality_mode"]

    new_cfg = AppConfig.model_validate(data)

    new_password: str | None = None
    if "opc" in payload and isinstance(payload["opc"], dict) and "password" in payload["opc"]:
        pw = payload["opc"]["password"]
        if pw is not None:
            new_password = str(pw)
    new_cfg.opc.password = cur.opc.password if new_password is None else new_password
    if not new_cfg.opc.username:
        new_cfg.opc.password = ""
    return new_cfg
