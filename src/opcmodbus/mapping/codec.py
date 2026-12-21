"""Кодирование значений OPC UA в регистры Modbus и обратно.

Порядок слов задаётся перестановкой байт big-endian представления значения
(байты A B C D ..., A — старший):

    ABCD — без перестановки (big-endian, слово за словом)
    CDAB — перестановка соседних 16-битных слов (для 32 бит: CD AB;
           для 64 бит: CD AB GH EF; для строк — в пределах каждой пары слов)
    BADC — перестановка байт внутри каждого слова (BA DC)
    DCBA — полный обратный порядок байт (для 32 бит: DC BA;
           для 64 бит: HG FE DC BA)
"""

from __future__ import annotations

import math
import struct
from typing import Any

from .model import DataType, WordOrder, register_count


class CodecError(ValueError):
    """Значение невозможно закодировать в выбранный тип."""


_INT_BOUNDS: dict[DataType, tuple[int, int, str]] = {
    DataType.int16: (-32768, 32767, ">h"),
    DataType.uint16: (0, 65535, ">H"),
    DataType.int32: (-2147483648, 2147483647, ">i"),
    DataType.uint32: (0, 4294967295, ">I"),
    DataType.int64: (-9223372036854775808, 9223372036854775807, ">q"),
    DataType.uint64: (0, 18446744073709551615, ">Q"),
}
_FLOAT_FMT: dict[DataType, str] = {DataType.float: ">f", DataType.double: ">d"}

_TRUE_STRINGS = {"true", "1", "yes", "on", "да", "истина", "вкл"}
_FALSE_STRINGS = {"false", "0", "no", "off", "нет", "ложь", "выкл", ""}


def _permute(data: bytes, order: WordOrder) -> bytes:
    """Перестановка байт (операция обратна сама себе)."""
    if order is WordOrder.ABCD or len(data) < 2:
        return data
    if order is WordOrder.DCBA:
        return bytes(reversed(data))
    out = bytearray(data)
    if order is WordOrder.CDAB:
        for i in range(0, len(data) - 3, 4):
            out[i : i + 2] = data[i + 2 : i + 4]
            out[i + 2 : i + 4] = data[i : i + 2]
        return bytes(out)
    if order is WordOrder.BADC:
        for i in range(0, len(data) - 1, 2):
            out[i] = data[i + 1]
            out[i + 1] = data[i]
        return bytes(out)
    raise CodecError(f"Неизвестный порядок слов: {order}")


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value != value:
            raise CodecError("NaN нельзя преобразовать в bool")
        return value != 0
    if isinstance(value, str):
        s = value.strip().lower()
        if s in _TRUE_STRINGS:
            return True
        if s in _FALSE_STRINGS:
            return False
        raise CodecError(f"Строка '{value}' не является логическим значением")
    raise CodecError(f"Тип {type(value).__name__} не подходит для bool")


def _to_number(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().replace(",", "."))
        except ValueError as exc:
            raise CodecError(f"Строка '{value}' не является числом") from exc
    raise CodecError(f"Тип {type(value).__name__} не подходит для числового типа")


def _round_half_away(x: float) -> int:
    return int(math.floor(x + 0.5)) if x >= 0 else int(math.ceil(x - 0.5))


def _bytes_to_registers(data: bytes) -> list[int]:
    return [(data[i] << 8) | data[i + 1] for i in range(0, len(data), 2)]


def _registers_to_bytes(regs: list[int]) -> bytes:
    out = bytearray()
    for r in regs:
        if not isinstance(r, int) or not (0 <= r <= 0xFFFF):
            raise CodecError(f"Недопустимое значение регистра: {r!r}")
        out.append((r >> 8) & 0xFF)
        out.append(r & 0xFF)
    return bytes(out)


def encode_engineering(
    value: Any,
    datatype: DataType,
    word_order: WordOrder = WordOrder.ABCD,
    length: int = 1,
    gain: float = 1.0,
    offset: float = 0.0,
) -> list[int]:
    """Закодировать инженерное значение в список 16-битных регистров.

    Для числовых типов применяется масштаб ``value * gain + offset`` и
    округление до ближайшего целого (half away from zero для целых типов)
    с ограничением диапазона типа. Для float/double переполнение — ошибка.
    """
    if datatype is DataType.bool:
        return [1 if _to_bool(value) else 0]

    if datatype is DataType.string:
        if isinstance(value, (bytes, bytearray)):
            raw = bytes(value)
        else:
            raw = str(value).encode("utf-8", errors="replace")
        width = length * 2
        raw = raw[:width].ljust(width, b"\x00")
        return _bytes_to_registers(_permute(raw, word_order))

    scaled = _to_number(value) * float(gain) + float(offset)
    if not math.isfinite(scaled):
        raise CodecError("Нечисловое значение (NaN/Inf)")

    if datatype in _INT_BOUNDS:
        lo, hi, fmt = _INT_BOUNDS[datatype]
        # Целые без масштабирования обрабатываем как int, чтобы не терять точность
        # больших 64-битных значений при переводе во float.
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and float(gain) == 1.0
            and float(offset) == 0.0
        ):
            number = value
        else:
            number = _round_half_away(scaled)
        raw = struct.pack(fmt, max(lo, min(hi, number)))
    elif datatype in _FLOAT_FMT:
        fmt = _FLOAT_FMT[datatype]
        try:
            raw = struct.pack(fmt, scaled)
        except (OverflowError, struct.error) as exc:
            raise CodecError(f"Переполнение {datatype.value}: {scaled}") from exc
        if datatype is DataType.float and not math.isfinite(struct.unpack(">f", raw)[0]):
            raise CodecError(f"Переполнение float: {scaled}")
    else:  # pragma: no cover - защита от расширения enum без кодера
        raise CodecError(f"Неподдерживаемый тип: {datatype}")

    expected = register_count(datatype)
    regs = _bytes_to_registers(_permute(raw, word_order))
    assert len(regs) == expected
    return regs


def encode_invalid(
    datatype: DataType,
    word_order: WordOrder = WordOrder.ABCD,
    length: int = 1,
) -> list[int]:
    """Закодировать маркер недостоверного значения для типа данных.

    Для float/double это +Inf (значение выше максимального конечного),
    для целых типов — максимальное представимое значение (выше него в
    регистре места нет), для bool — 0xFFFF (не 0/1), для string — все
    регистры 0xFFFF. Маркер кодируется с тем же порядком слов, что и
    обычные значения, чтобы мастер декодировал его как +Inf / максимум.
    """
    if datatype is DataType.bool:
        return [0xFFFF]
    if datatype is DataType.string:
        return [0xFFFF] * max(1, int(length))
    if datatype in _FLOAT_FMT:
        raw = struct.pack(_FLOAT_FMT[datatype], math.inf)
    elif datatype in _INT_BOUNDS:
        raw = struct.pack(_INT_BOUNDS[datatype][2], _INT_BOUNDS[datatype][1])
    else:  # pragma: no cover - защита от расширения enum без кодера
        raise CodecError(f"Неподдерживаемый тип: {datatype}")
    return _bytes_to_registers(_permute(raw, word_order))


def decode_registers(
    regs: list[int],
    datatype: DataType,
    word_order: WordOrder = WordOrder.ABCD,
    length: int = 1,
) -> Any:
    """Обратное преобразование регистров в значение Python (для монитора и тестов)."""
    expected = register_count(datatype, length)
    if len(regs) != expected:
        raise CodecError(f"Ожидалось {expected} регистров, получено {len(regs)}")
    raw = _permute(_registers_to_bytes(regs), word_order)

    if datatype is DataType.bool:
        return bool(regs[0] & 0x0001)
    if datatype is DataType.string:
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    if datatype in _INT_BOUNDS:
        return struct.unpack(_INT_BOUNDS[datatype][2], raw)[0]
    if datatype in _FLOAT_FMT:
        return struct.unpack(_FLOAT_FMT[datatype], raw)[0]
    raise CodecError(f"Неподдерживаемый тип: {datatype}")  # pragma: no cover
