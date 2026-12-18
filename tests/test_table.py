import io

from openpyxl import load_workbook

from opcmodbus.mapping.model import Area, DataType, OnError, TagMapping, WordOrder
from opcmodbus.mapping.table import (
    EXPORT_COLUMNS,
    mappings_from_csv,
    mappings_to_csv,
    mappings_to_xlsx,
)


def sample():
    return [
        TagMapping(
            node_id="ns=2;s=Line1.Temp", name="Температура", area=Area.input, address=10,
            datatype=DataType.float, word_order=WordOrder.CDAB, gain=0.1, offset=-40.0,
            on_error=OnError.constant, error_value=-999.0, deadband=0.05, comment="Печь №1; зона 2",
        ),
        TagMapping(
            node_id="ns=2;s=Line1.Run", name="Работа", area=Area.holding, address=0,
            datatype=DataType.bool, on_error=OnError.zero, enabled=False,
        ),
        TagMapping(
            node_id="ns=2;s=Line1.Label", name="Метка", area=Area.holding, address=None,
            datatype=DataType.string, length=8, word_order=WordOrder.DCBA,
        ),
    ]


def test_csv_roundtrip():
    src = sample()
    text = mappings_to_csv(src)
    assert text.startswith("\ufeff")
    assert ";" in text.splitlines()[0]
    parsed, errors = mappings_from_csv(text)
    assert errors == []
    assert len(parsed) == 3
    for a, b in zip(src, parsed):
        assert b.node_id == a.node_id
        assert b.name == a.name
        assert b.enabled == a.enabled
        assert b.area is a.area
        assert b.address == a.address
        assert b.datatype is a.datatype
        assert b.word_order is a.word_order
        assert b.length == a.length
        assert b.gain == a.gain
        assert b.offset == a.offset
        assert b.on_error is a.on_error
        assert b.error_value == a.error_value
        assert b.deadband == a.deadband
        assert b.comment == a.comment


def test_csv_comma_delimiter_and_russian_aliases():
    csv_text = (
        "node_id,name,enabled,area,datatype,address,word_order,gain\n"
        "ns=2;s=A,Тег,да,HR,Real,100,cdab,1,5\n".replace(",1,5", ",\"1,5\"")
    )
    parsed, errors = mappings_from_csv(csv_text)
    assert errors == []
    m = parsed[0]
    assert m.area is Area.holding
    assert m.datatype is DataType.float
    assert m.address == 100
    assert m.gain == 1.5
    assert m.word_order is WordOrder.CDAB
    assert m.enabled is True


def test_csv_import_from_modbus_ref():
    # NodeId содержит ';', поэтому в CSV с разделителем ';' он заключается в кавычки
    text = (
        'node_id;area;modbus_ref;datatype\n'
        '"ns=2;s=A";;40100;int16\n'
        '"ns=2;s=B";input;30005;uint16\n'
    )
    parsed, errors = mappings_from_csv(text)
    assert errors == []
    assert parsed[0].area is Area.holding and parsed[0].address == 99
    assert parsed[1].area is Area.input and parsed[1].address == 4


def test_csv_import_errors_collected():
    text = (
        "node_id;datatype;address\n"
        '"ns=2;s=A";int16;5\n'
        ";int16;6\n"
        '"ns=2;s=B";weird;7\n'
        '"ns=2;s=C";int16;notanumber\n'
    )
    parsed, errors = mappings_from_csv(text)
    assert len(parsed) == 1
    assert len(errors) == 3
    assert all("Строка" in e for e in errors)


def test_csv_missing_node_id_column():
    parsed, errors = mappings_from_csv("name;address\nA;1\n")
    assert parsed == []
    assert errors and "node_id" in errors[0]


def test_xlsx_export():
    data = mappings_to_xlsx(sample())
    assert data[:2] == b"PK"
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames[0] == "Карта регистров"
    ws = wb["Карта регистров"]
    header = [c.value for c in ws[1]]
    assert header == EXPORT_COLUMNS
    assert ws.max_row == 4
    assert ws["A2"].value == "Температура"
    assert ws["B2"].value == "ns=2;s=Line1.Temp"
    assert ws["E2"].value == 10
