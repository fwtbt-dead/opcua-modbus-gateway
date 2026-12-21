"""Конфигурация шлюза: модель, загрузка и атомарное сохранение в config.json."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .mapping.model import TagMapping
from .secrets import protect, unprotect

log = logging.getLogger(__name__)

APP_DIR_NAME = "OpcUaModbusGateway"

SECURITY_POLICIES = [
    "None",
    "Basic256Sha256",
    "Aes128_Sha256_RsaOaep",
    "Aes256_Sha256_RsaPss",
    "Basic256",
    "Basic128Rsa15",
]
SECURITY_MODES = ["None", "Sign", "SignAndEncrypt"]
MODBUS_TRANSPORTS = ["rtu", "rtu_tcp", "tcp"]


def default_data_dir() -> Path:
    """Каталог данных: ProgramData на Windows, ~/.opcmodbus в остальных ОС."""
    override = os.environ.get("OPCMODBUS_DATA_DIR")
    if override:
        return Path(override)
    program_data = os.environ.get("PROGRAMDATA")
    if program_data:
        return Path(program_data) / APP_DIR_NAME
    return Path.home() / ".opcmodbus"


def default_config_path() -> Path:
    override = os.environ.get("OPCMODBUS_CONFIG")
    if override:
        return Path(override)
    return default_data_dir() / "config.json"


class OpcConfig(BaseModel):
    endpoint: str = "opc.tcp://localhost:4840"
    security_policy: str = "None"
    security_mode: str = "None"
    username: str = ""
    # Пароль хранится в памяти; в файл пишется только в зашифрованном виде (password_enc).
    password: str = Field(default="", exclude=True)
    password_enc: str = ""
    timeout: float = Field(default=10.0, ge=0.5, le=300.0)
    publishing_interval: int = Field(default=250, ge=50, le=60000)
    sampling_interval: int = Field(default=250, ge=0, le=60000)
    queue_size: int = Field(default=10, ge=1, le=1000)

    @field_validator("endpoint")
    @classmethod
    def _strip_endpoint(cls, v: str) -> str:
        return v.strip()

    @field_validator("security_policy")
    @classmethod
    def _policy_known(cls, v: str) -> str:
        if v not in SECURITY_POLICIES:
            raise ValueError(f"Неизвестная политика безопасности: {v}")
        return v

    @field_validator("security_mode")
    @classmethod
    def _mode_known(cls, v: str) -> str:
        if v not in SECURITY_MODES:
            raise ValueError(f"Неизвестный режим безопасности: {v}")
        return v

    @model_validator(mode="after")
    def _security_consistency(self) -> "OpcConfig":
        if self.security_policy == "None" and self.security_mode != "None":
            raise ValueError(
                "Для политики None режим безопасности должен быть None"
            )
        if self.security_policy != "None" and self.security_mode == "None":
            raise ValueError(
                "Для защищённой политики выберите режим Sign или SignAndEncrypt"
            )
        return self


class SerialConfig(BaseModel):
    port: str = "COM1"
    baudrate: int = Field(default=9600, ge=50, le=4_000_000)
    bytesize: Literal[5, 6, 7, 8] = 8
    parity: Literal["N", "E", "O", "M", "S"] = "N"
    stopbits: float = 1
    timeout: float = Field(default=0.2, ge=0.01, le=10.0)

    @field_validator("port")
    @classmethod
    def _strip_port(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Не задан COM-порт")
        return v

    @field_validator("stopbits")
    @classmethod
    def _stopbits_valid(cls, v: float) -> float:
        if v not in (1, 1.5, 2):
            raise ValueError("Число стоп-бит должно быть 1, 1.5 или 2")
        return v


class TransportConfig(BaseModel):
    """Транспорт Modbus slave: RTU (COM), RTU over TCP или Modbus TCP (TCP-сервер)."""

    mode: Literal["rtu", "rtu_tcp", "tcp"] = "rtu"
    host: str = "0.0.0.0"
    port: int = Field(default=502, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def _strip_host(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Не задан адрес прослушивания TCP")
        return v

    @property
    def is_tcp(self) -> bool:
        return self.mode in ("rtu_tcp", "tcp")

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"


class SlaveConfig(BaseModel):
    unit_id: int = Field(default=1, ge=1, le=247)
    holding_size: int = Field(default=1000, ge=1, le=65535)
    input_size: int = Field(default=1000, ge=1, le=65535)


class WebConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)


class GeneralConfig(BaseModel):
    autostart: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class AppConfig(BaseModel):
    version: int = 1
    quality_mode: Literal["good_only", "good_or_uncertain"] = "good_only"
    opc: OpcConfig = Field(default_factory=OpcConfig)
    transport: TransportConfig = Field(default_factory=TransportConfig)
    serial: SerialConfig = Field(default_factory=SerialConfig)
    slave: SlaveConfig = Field(default_factory=SlaveConfig)
    register_map: list[TagMapping] = Field(default_factory=list)
    web: WebConfig = Field(default_factory=WebConfig)
    general: GeneralConfig = Field(default_factory=GeneralConfig)


def config_to_file_data(cfg: AppConfig) -> dict:
    """Сериализация для записи на диск: пароль шифруется, открытого текста нет."""
    data = cfg.model_dump(mode="json")
    opc = data.setdefault("opc", {})
    opc.pop("password", None)
    opc["password_enc"] = protect(cfg.opc.password) if cfg.opc.password else ""
    return data


def config_from_file_data(data: dict) -> AppConfig:
    """Загрузка из файла: расшифровка пароля, поддержка legacy-поля password."""
    raw = dict(data or {})
    raw_opc = dict(raw.get("opc") or {})
    legacy_password = raw_opc.pop("password", None)
    cfg = AppConfig.model_validate(raw)
    if cfg.opc.password_enc:
        cfg.opc.password = unprotect(cfg.opc.password_enc)
    elif legacy_password:
        cfg.opc.password = str(legacy_password)
    return cfg


class ConfigStore:
    """Хранилище config.json с атомарной записью."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.config = AppConfig()
        self.load()

    def load(self) -> AppConfig:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                self.config = config_from_file_data(raw)
            except Exception as exc:
                log.error("Ошибка чтения конфигурации %s: %s", self.path, exc)
                raise
        else:
            self.config = AppConfig()
        return self.config

    def save(self, cfg: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            config_to_file_data(cfg), ensure_ascii=False, indent=2
        )
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)
        self.config = cfg

    def public_config(self) -> dict:
        """Конфигурация для API/UI: без пароля, но с признаком password_set."""
        data = self.config.model_dump(mode="json")
        data["opc"].pop("password", None)
        data["opc"].pop("password_enc", None)
        data["opc"]["password_set"] = bool(self.config.opc.password)
        return data
