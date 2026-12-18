"""Модель карты регистров: тег OPC UA -> область и адрес Modbus."""

from __future__ import annotations

import uuid
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class Area(str, Enum):
    holding = "holding"
    input = "input"

    @property
    def title(self) -> str:
        return "Holding (4xxxx)" if self is Area.holding else "Input (3xxxx)"

    @property
    def fc(self) -> int:
        """Функция чтения Modbus для области."""
        return 3 if self is Area.holding else 4


class DataType(str, Enum):
    bool = "bool"
    int16 = "int16"
    uint16 = "uint16"
    int32 = "int32"
    uint32 = "uint32"
    float = "float"
    int64 = "int64"
    uint64 = "uint64"
    double = "double"
    string = "string"


class WordOrder(str, Enum):
    """Порядок байт значения (big-endian поток A B C D ...) в регистрах Modbus."""

    ABCD = "ABCD"
    CDAB = "CDAB"
    BADC = "BADC"
    DCBA = "DCBA"


class OnError(str, Enum):
    hold_last = "hold_last"  # оставить последнее достоверное значение
    zero = "zero"  # записать нули
    constant = "constant"  # записать error_value (в инженерных единицах)


_COUNT_BY_TYPE: dict[DataType, int] = {
    DataType.bool: 1,
    DataType.int16: 1,
    DataType.uint16: 1,
    DataType.int32: 2,
    DataType.uint32: 2,
    DataType.float: 2,
    DataType.int64: 4,
    DataType.uint64: 4,
    DataType.double: 4,
}

MAX_STRING_REGISTERS = 125


def register_count(datatype: DataType, length: int = 1) -> int:
    """Сколько 16-битных регистров занимает значение."""
    if datatype is DataType.string:
        return max(1, int(length))
    return _COUNT_BY_TYPE[datatype]


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


class TagMapping(BaseModel):
    """Одна запись карты регистров."""

    id: str = Field(default_factory=_new_id)
    node_id: str
    name: str = ""
    enabled: bool = True
    area: Area = Area.holding
    address: int | None = None
    datatype: DataType = DataType.float
    word_order: WordOrder = WordOrder.ABCD
    length: int = Field(default=1, ge=1, le=MAX_STRING_REGISTERS)
    gain: float = 1.0
    offset: float = 0.0
    on_error: OnError = OnError.hold_last
    error_value: float = 0.0
    deadband: float = Field(default=0.0, ge=0.0)
    comment: str = ""

    @field_validator("node_id")
    @classmethod
    def _node_id_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("NodeId не может быть пустым")
        return v

    @field_validator("address")
    @classmethod
    def _address_range(cls, v: int | None) -> int | None:
        if v is not None and not (0 <= v <= 65535):
            raise ValueError("Адрес должен быть в диапазоне 0..65535")
        return v

    @field_validator("gain", "offset", "error_value")
    @classmethod
    def _finite(cls, v: float) -> float:
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("Значение должно быть конечным числом")
        return v

    @property
    def registers(self) -> int:
        return register_count(self.datatype, self.length)

    @property
    def title(self) -> str:
        return self.name or self.node_id

    def modbus_ref(self) -> str:
        """Ссылка в нотации Modbus (4xxxx / 3xxxx) для отображения."""
        if self.address is None:
            return ""
        base = 40001 if self.area is Area.holding else 30001
        return str(base + self.address)
