"""Клиент OPC UA: подключение (включая защищённые режимы), обзор дерева, чтение."""

from __future__ import annotations

import asyncio
import logging
import math
import socket
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from asyncua import Client, ua
from asyncua.crypto.security_policies import (
    SecurityPolicyAes128Sha256RsaOaep,
    SecurityPolicyAes256Sha256RsaPss,
    SecurityPolicyBasic128Rsa15,
    SecurityPolicyBasic256,
    SecurityPolicyBasic256Sha256,
    SecurityPolicyNone,
)

from ..config import OpcConfig
from ..mapping.model import DataType
from .discovery import normalize_endpoint

log = logging.getLogger(__name__)

POLICY_CLASSES = {
    "None": SecurityPolicyNone,
    "Basic256Sha256": SecurityPolicyBasic256Sha256,
    "Aes128_Sha256_RsaOaep": SecurityPolicyAes128Sha256RsaOaep,
    "Aes256_Sha256_RsaPss": SecurityPolicyAes256Sha256RsaPss,
    "Basic256": SecurityPolicyBasic256,
    "Basic128Rsa15": SecurityPolicyBasic128Rsa15,
}
MODE_ENUMS = {
    "None": ua.MessageSecurityMode.None_,
    "Sign": ua.MessageSecurityMode.Sign,
    "SignAndEncrypt": ua.MessageSecurityMode.SignAndEncrypt,
}

OPC_TO_DATATYPE: dict[str, DataType] = {
    "Boolean": DataType.bool,
    "SByte": DataType.int16,
    "Byte": DataType.uint16,
    "Int16": DataType.int16,
    "UInt16": DataType.uint16,
    "Int32": DataType.int32,
    "UInt32": DataType.uint32,
    "Int64": DataType.int64,
    "UInt64": DataType.uint64,
    "Float": DataType.float,
    "Double": DataType.double,
    "String": DataType.string,
}


def suggest_datatype(opc_type_name: str | None) -> str | None:
    """Предложить тип регистров по имени типа OPC UA."""
    if not opc_type_name:
        return None
    dt = OPC_TO_DATATYPE.get(opc_type_name)
    return dt.value if dt else None


def jsonable(value: Any) -> Any:
    """Привести значение OPC UA к JSON-совместимому виду для отображения."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)  # NaN/Inf недопустимы в строгом JSON
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex(" ")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value[:50]]
    return str(value)


class OpcSession:
    """Одно подключение к OPC UA серверу для обзора/чтения (не для движка)."""

    def __init__(self, cfg: OpcConfig, cert_dir: Path | None = None):
        self.cfg = cfg
        self.cert_dir = Path(cert_dir) if cert_dir else None
        self.client: Client | None = None

    def _require(self) -> Client:
        if self.client is None:
            raise RuntimeError("Нет подключения к OPC UA серверу")
        return self.client

    def _ensure_cert(self, client: Client) -> tuple[Path, Path]:
        cert_dir = self.cert_dir or Path.home() / ".opcmodbus" / "certs"
        cert_dir.mkdir(parents=True, exist_ok=True)
        key_file = cert_dir / "client_key.pem"
        cert_file = cert_dir / "client_cert.pem"
        return key_file, cert_file

    async def connect(self) -> Client:
        cfg = self.cfg
        url = normalize_endpoint(cfg.endpoint)
        client = Client(url, timeout=cfg.timeout)
        if cfg.security_policy != "None":
            policy_cls = POLICY_CLASSES.get(cfg.security_policy)
            mode_enum = MODE_ENUMS.get(cfg.security_mode)
            if policy_cls is None or mode_enum is None:
                raise ValueError(
                    f"Неподдерживаемая комбинация безопасности: {cfg.security_policy}/{cfg.security_mode}"
                )
            key_file, cert_file = self._ensure_cert(client)
            if not (key_file.exists() and cert_file.exists()):
                await client.setup_self_signed_certificate(
                    key_file,
                    cert_file,
                    subject_attrs={
                        "commonName": "OpcModbusGateway",
                        "organizationName": "OpcModbus",
                    },
                    host_name=socket.gethostname(),
                )
            await client.set_security(
                policy_cls, str(cert_file), str(key_file), mode=mode_enum
            )
        if cfg.username:
            client.set_user(cfg.username)
            client.set_password(cfg.password or "")
        await client.connect()
        self.client = client
        return client

    async def disconnect(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            with suppress(Exception):
                await client.disconnect()

    async def browse(self, node_id: str | None = None, limit: int = 5000) -> list[dict]:
        """Дочерние узлы: папки (Object/View) и переменные (Variable)."""
        client = self._require()
        parent = client.get_node(node_id) if node_id else client.get_objects_node()
        children = await parent.get_children()
        out: list[dict] = []
        for ch in children[:limit]:
            try:
                node_class = await ch.read_node_class()
                browse_name = await ch.read_browse_name()
                display_name = (await ch.read_display_name()).Text or browse_name.Name
                nid = ch.nodeid.to_string()
            except Exception as exc:  # узел мог исчезнуть/быть недоступным
                log.debug("browse: пропущен узел (%s)", exc)
                continue
            cls_name = node_class.name
            item: dict[str, Any] = {
                "node_id": nid,
                "name": browse_name.Name or display_name,
                "display_name": display_name,
                "node_class": cls_name,
                "expandable": node_class in (ua.NodeClass.Object, ua.NodeClass.View),
                "datatype": None,
                "opc_type": None,
                "suggested": None,
                "writable": False,
            }
            if node_class is ua.NodeClass.Variable:
                try:
                    dt_id = await ch.read_data_type()
                    dt_name = (await client.get_node(dt_id).read_browse_name()).Name
                    item["opc_type"] = dt_name
                    item["datatype"] = suggest_datatype(dt_name)
                    item["suggested"] = item["datatype"]
                    item["opc_type"] = dt_name
                except Exception as exc:
                    log.debug("browse: не удалось определить тип %s (%s)", nid, exc)
                try:
                    # asyncua 2.x: get_access_level() возвращает множество битов AccessLevel
                    access = await ch.get_access_level()
                    item["writable"] = ua.AccessLevel.CurrentWrite in access
                except Exception:
                    pass
            out.append(item)
        out.sort(key=lambda it: (0 if it["expandable"] else 1, it["display_name"].lower()))
        return out

    async def read_values(self, node_ids: list[str]) -> dict[str, dict]:
        """Прочитать текущие значения узлов (для предпросмотра в UI)."""
        client = self._require()

        async def one(nid: str) -> tuple[str, dict]:
            res: dict[str, Any] = {
                "node_id": nid,
                "value": None,
                "status": "Bad",
                "good": False,
                "error": None,
                "opc_type": None,
                "timestamp": None,
            }
            try:
                node = client.get_node(nid)
                dv = await asyncio.wait_for(node.read_data_value(), max(2.0, self.cfg.timeout))
                res["value"] = jsonable(dv.Value.Value if dv.Value is not None else None)
                if dv.Value is not None and dv.Value.VariantType is not None:
                    res["opc_type"] = dv.Value.VariantType.name
                sc = dv.StatusCode
                res["status"] = sc.name if sc is not None else "Good"
                res["good"] = bool(sc is None or sc.is_good())
                ts = dv.SourceTimestamp
                res["timestamp"] = ts.isoformat() if ts else None
            except Exception as exc:
                res["error"] = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
            return nid, res

        pairs = await asyncio.gather(*(one(n) for n in node_ids))
        return dict(pairs)

    async def read_server_info(self) -> dict:
        """Краткая информация о сервере после подключения."""
        client = self._require()
        info: dict[str, Any] = {
            "endpoint": self.cfg.endpoint,
            "server_status": None,
            "server_time": None,
            "namespaces": [],
        }
        try:
            info["namespaces"] = await client.get_namespace_array()
        except Exception:
            pass
        try:
            state = await client.get_node("i=2259").read_value()  # ServerStatus.State
            info["server_status"] = getattr(state, "name", None) or str(state)
        except Exception as exc:
            log.debug("read_server_info: state: %s", exc)
        try:
            cur_time = await client.get_node("i=2258").read_value()  # ServerStatus.CurrentTime
            if isinstance(cur_time, datetime):
                info["server_time"] = cur_time.isoformat()
        except Exception as exc:
            log.debug("read_server_info: time: %s", exc)
        return info


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
