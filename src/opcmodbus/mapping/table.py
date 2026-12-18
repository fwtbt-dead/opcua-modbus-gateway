"""Экспорт/импорт карты регистров в CSV и XLSX."""

from __future__ import annotations

import csv
import io
from typing import Any

from .model import Area, DataType, OnError, TagMapping, WordOrder, register_count

EXPORT_COLUMNS = [
    "name",
    "node_id",
    "enabled",
    "area",
    "address",
    "modbus_ref",
    "datatype",
    "registers",
    "word_order",
    "gain",
    "offset",
    "length",
    "on_error",
    "error_value",
    "deadband",
    "comment",
]

# Колонки, которые читаются при импорте (modbus_ref и registers — только для справки)
IMPORT_COLUMNS = [
    "name",
    "node_id",
    "enabled",
    "area",
    "address",
    "modbus_ref",
    "datatype",
    "word_order",
    "gain",
    "offset",
    "length",
    "on_error",
    "error_value",
    "deadband",
    "comment",
]

_AREA_ALIASES = {
    "holding": Area.holding, "hr": Area.holding, "h": Area.holding,
    "4": Area.holding, "4x": Area.holding, "4xxxx": Area.holding,
    "input": Area.input, "ir": Area.input, "i": Area.input,
    "3": Area.input, "3x": Area.input, "3xxxx": Area.input,
}
_DATATYPE_ALIASES = {
    "bool": DataType.bool, "boolean": DataType.bool, "bit": DataType.bool,
    "int16": DataType.int16, "short": DataType.int16, "int": DataType.int16,
    "uint16": DataType.uint16, "ushort": DataType.uint16, "word": DataType.uint16,
    "int32": DataType.int32, "dint": DataType.int32, "dword_s": DataType.int32,
    "uint32": DataType.uint32, "udint": DataType.uint32, "dword": DataType.uint32,
    "float": DataType.float, "real": DataType.float, "single": DataType.float,
    "int64": DataType.int64, "lint": DataType.int64,
    "uint64": DataType.uint64, "ulint": DataType.uint64,
    "double": DataType.double, "lreal": DataType.double,
    "string": DataType.string, "str": DataType.string,
}
_ON_ERROR_ALIASES = {
    "hold_last": OnError.hold_last, "hold": OnError.hold_last,
    "last": OnError.hold_last, "keep": OnError.hold_last,
    "zero": OnError.zero, "0": OnError.zero,
    "constant": OnError.constant, "const": OnError.constant,
}
_TRUE = {"1", "true", "yes", "y", "on", "да", "истина", "вкл", "x"}
_FALSE = {"0", "false", "no", "n", "off", "нет", "ложь", "выкл", ""}


def _row(m: TagMapping) -> dict[str, Any]:
    return {
        "name": m.name,
        "node_id": m.node_id,
        "enabled": "1" if m.enabled else "0",
        "area": m.area.value,
        "address": "" if m.address is None else m.address,
        "modbus_ref": m.modbus_ref(),
        "datatype": m.datatype.value,
        "registers": m.registers,
        "word_order": m.word_order.value,
        "gain": m.gain,
        "offset": m.offset,
        "length": m.length,
        "on_error": m.on_error.value,
        "error_value": m.error_value,
        "deadband": m.deadband,
        "comment": m.comment,
    }


def mappings_to_csv(mappings: list[TagMapping]) -> str:
    """CSV с разделителем ';' и BOM — открывается в русском Excel без настроек."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, delimiter=";", lineterminator="\r\n")
    writer.writeheader()
    for m in mappings:
        writer.writerow(_row(m))
    return "\ufeff" + buf.getvalue()


def _parse_area(raw: str, default: Area = Area.holding) -> Area:
    s = (raw or "").strip().lower()
    if not s:
        return default
    if s not in _AREA_ALIASES:
        raise ValueError(f"неизвестная область '{raw}'")
    return _AREA_ALIASES[s]


def _parse_datatype(raw: str) -> DataType:
    s = (raw or "").strip().lower()
    if s not in _DATATYPE_ALIASES:
        raise ValueError(f"неизвестный тип данных '{raw}'")
    return _DATATYPE_ALIASES[s]


def _parse_float(raw: Any, default: float, field: str) -> float:
    s = "" if raw is None else str(raw).strip().replace(",", ".")
    if not s:
        return default
    try:
        return float(s)
    except ValueError as exc:
        raise ValueError(f"поле {field}: '{raw}' не число") from exc


def _parse_int(raw: Any, default: int | None, field: str) -> int | None:
    s = "" if raw is None else str(raw).strip()
    if not s:
        return default
    try:
        return int(float(s.replace(",", ".")))
    except ValueError as exc:
        raise ValueError(f"поле {field}: '{raw}' не целое число") from exc


def mappings_from_csv(text: str) -> tuple[list[TagMapping], list[str]]:
    """Разобрать CSV. Возвращает (записи, список ошибок по строкам)."""
    if text.startswith("\ufeff"):
        text = text[1:]
    header_line = text.splitlines()[0] if text.strip() else ""
    delimiter = ";" if header_line.count(";") >= header_line.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames or "node_id" not in [f.strip() for f in reader.fieldnames]:
        return [], ["В заголовке CSV нет обязательной колонки node_id"]

    result: list[TagMapping] = []
    errors: list[str] = []
    for line_no, raw_row in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v if v is not None else "") for k, v in raw_row.items()}
        if not any(str(v).strip() for v in row.values()):
            continue
        try:
            node_id = str(row.get("node_id", "")).strip()
            if not node_id:
                raise ValueError("не заполнен node_id")
            area = _parse_area(str(row.get("area", "")))
            datatype = _parse_datatype(str(row.get("datatype", "float")))

            addr_raw = str(row.get("address", "")).strip()
            address: int | None
            if addr_raw:
                address = _parse_int(addr_raw, None, "address")
            else:
                ref = str(row.get("modbus_ref", "")).strip()
                address = None
                if ref:
                    ref_int = _parse_int(ref, None, "modbus_ref")
                    if ref_int is not None and 40001 <= ref_int <= 49999:
                        area, address = Area.holding, ref_int - 40001
                    elif ref_int is not None and 30001 <= ref_int <= 39999:
                        area, address = Area.input, ref_int - 30001
                    elif ref_int is not None and 0 <= ref_int <= 65535:
                        address = ref_int

            enabled_raw = str(row.get("enabled", "1")).strip().lower()
            if enabled_raw in _TRUE:
                enabled = True
            elif enabled_raw in _FALSE:
                enabled = False
            else:
                raise ValueError(f"поле enabled: непонятное значение '{enabled_raw}'")

            wo_raw = str(row.get("word_order", "ABCD")).strip().upper() or "ABCD"
            try:
                word_order = WordOrder(wo_raw)
            except ValueError as exc:
                raise ValueError(f"неизвестный порядок слов '{wo_raw}'") from exc

            oe_raw = str(row.get("on_error", "hold_last")).strip().lower() or "hold_last"
            if oe_raw not in _ON_ERROR_ALIASES:
                raise ValueError(f"неизвестная политика on_error '{oe_raw}'")
            on_error = _ON_ERROR_ALIASES[oe_raw]

            m = TagMapping(
                node_id=node_id,
                name=str(row.get("name", "")).strip(),
                enabled=enabled,
                area=area,
                address=address,
                datatype=datatype,
                word_order=word_order,
                length=_parse_int(row.get("length"), 1, "length") or 1,
                gain=_parse_float(row.get("gain"), 1.0, "gain"),
                offset=_parse_float(row.get("offset"), 0.0, "offset"),
                on_error=on_error,
                error_value=_parse_float(row.get("error_value"), 0.0, "error_value"),
                deadband=_parse_float(row.get("deadband"), 0.0, "deadband"),
                comment=str(row.get("comment", "")).strip(),
            )
            result.append(m)
        except Exception as exc:
            errors.append(f"Строка {line_no}: {exc}")
    return result, errors


def mappings_to_xlsx(mappings: list[TagMapping]) -> bytes:
    """Книга Excel с листом «Карта регистров»."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Карта регистров"
    ws.append(EXPORT_COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2F5597")
        cell.alignment = Alignment(horizontal="center")
    for m in mappings:
        r = _row(m)
        ws.append([r[c] for c in EXPORT_COLUMNS])

    widths = {
        "name": 32, "node_id": 40, "comment": 30,
    }
    for idx, col in enumerate(EXPORT_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = widths.get(col, 13)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    summary = wb.create_sheet("Параметры")
    summary.append(["Параметр", "Значение"])
    summary.append(["Область", "Holding (4xxxx) / Input (3xxxx)"])
    summary.append(["Адресация", "0..N-1 (Modbus-ссылка = 40001/30001 + адрес)"])
    summary.append(["Порядок слов", "ABCD / CDAB / BADC / DCBA"])
    summary["A1"].font = Font(bold=True)
    summary["B1"].font = Font(bold=True)
    summary.column_dimensions["A"].width = 22
    summary.column_dimensions["B"].width = 70

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
