import math
import struct

import pytest

from opcmodbus.mapping.codec import CodecError, decode_registers, encode_engineering, encode_invalid
from opcmodbus.mapping.model import DataType, WordOrder


def enc(value, dtype, order=WordOrder.ABCD, **kw):
    return encode_engineering(value, dtype, order, **kw)


def dec(regs, dtype, order=WordOrder.ABCD, **kw):
    return decode_registers(regs, dtype, order, **kw)


class TestWordOrder32:
    """Float 1.0 = 0x3F800000 (байты 3F 80 00 00)."""

    @pytest.mark.parametrize(
        "order,expected",
        [
            (WordOrder.ABCD, [0x3F80, 0x0000]),
            (WordOrder.CDAB, [0x0000, 0x3F80]),
            (WordOrder.BADC, [0x803F, 0x0000]),
            (WordOrder.DCBA, [0x0000, 0x803F]),
        ],
    )
    def test_float_one(self, order, expected):
        assert enc(1.0, DataType.float, order) == expected
        assert dec(expected, DataType.float, order) == 1.0

    @pytest.mark.parametrize(
        "order,expected",
        [
            (WordOrder.ABCD, [0xFFFF, 0xFFFE]),
            (WordOrder.CDAB, [0xFFFE, 0xFFFF]),
            (WordOrder.BADC, [0xFFFF, 0xFEFF]),
            (WordOrder.DCBA, [0xFEFF, 0xFFFF]),
        ],
    )
    def test_int32_minus_two(self, order, expected):
        assert enc(-2, DataType.int32, order) == expected
        assert dec(expected, DataType.int32, order) == -2


class TestWordOrder64:
    def test_double_one(self):
        assert enc(1.0, DataType.double, WordOrder.ABCD) == [0x3FF0, 0, 0, 0]
        assert enc(1.0, DataType.double, WordOrder.CDAB) == [0, 0x3FF0, 0, 0]
        assert enc(1.0, DataType.double, WordOrder.BADC) == [0xF03F, 0, 0, 0]
        assert enc(1.0, DataType.double, WordOrder.DCBA) == [0, 0, 0, 0xF03F]
        for order in WordOrder:
            regs = enc(1.0, DataType.double, order)
            assert len(regs) == 4
            assert dec(regs, DataType.double, order) == 1.0

    def test_uint64_bytes(self):
        value = 0x0102030405060708
        be = struct.pack(">Q", value)
        assert enc(value, DataType.uint64, WordOrder.ABCD) == [0x0102, 0x0304, 0x0506, 0x0708]
        assert enc(value, DataType.uint64, WordOrder.CDAB) == [0x0304, 0x0102, 0x0708, 0x0506]
        assert enc(value, DataType.uint64, WordOrder.BADC) == [0x0201, 0x0403, 0x0605, 0x0807]
        assert enc(value, DataType.uint64, WordOrder.DCBA) == [0x0807, 0x0605, 0x0403, 0x0201]
        for order in WordOrder:
            assert dec(enc(value, DataType.uint64, order), DataType.uint64, order) == value
        assert be[0] == 0x01


class TestIntegerTypes:
    @pytest.mark.parametrize(
        "dtype,value",
        [
            (DataType.int16, -32768),
            (DataType.int16, 32767),
            (DataType.uint16, 0),
            (DataType.uint16, 65535),
            (DataType.int32, -2147483648),
            (DataType.uint32, 4294967295),
            (DataType.int64, -9223372036854775808),
            (DataType.uint64, 18446744073709551615),
        ],
    )
    def test_roundtrip_bounds(self, dtype, value):
        for order in WordOrder:
            regs = enc(value, dtype, order)
            assert dec(regs, dtype, order) == value

    def test_clamping(self):
        assert enc(40000, DataType.int16) == [32767]
        assert enc(-40000, DataType.int16) == [(-32768) & 0xFFFF]
        assert enc(-5, DataType.uint16) == [0]
        assert enc(70000, DataType.uint16) == [65535]
        assert enc(2**40, DataType.int32) == [0x7FFF, 0xFFFF]
        assert enc(-1, DataType.uint32) == [0, 0]
        # точность 64-битных целых без масштабирования сохраняется
        assert enc(2**63 - 1, DataType.int64) == [0x7FFF, 0xFFFF, 0xFFFF, 0xFFFF]
        assert dec(enc(1234567890123456789, DataType.uint64), DataType.uint64) == 1234567890123456789

    def test_rounding_half_away_from_zero(self):
        assert enc(2.5, DataType.int16) == [3]
        assert enc(-2.5, DataType.int16) == [(-3) & 0xFFFF]
        assert enc(0.5, DataType.int16) == [1]
        assert enc(-0.5, DataType.int16) == [(-1) & 0xFFFF]
        assert enc(25.74, DataType.int16, gain=10) == [257]

    def test_gain_offset(self):
        regs = enc(100.0, DataType.int16, gain=10, offset=-5)
        assert dec(regs, DataType.int16) == 995

    def test_uint16_single_register(self):
        assert enc(0x1234, DataType.uint16, WordOrder.ABCD) == [0x1234]
        # для одного регистра DCBA меняет местами байты внутри него
        assert enc(0x1234, DataType.uint16, WordOrder.DCBA) == [0x3412]
        assert dec([0x3412], DataType.uint16, WordOrder.DCBA) == 0x1234


class TestBoolAndString:
    @pytest.mark.parametrize("value,expected", [(True, 1), (False, 0), (1, 1), (0, 0), (2.5, 1), ("true", 1), ("нет", 0), ("ДА", 1)])
    def test_bool(self, value, expected):
        assert enc(value, DataType.bool) == [expected]

    def test_bool_invalid(self):
        with pytest.raises(CodecError):
            enc("maybe", DataType.bool)
        with pytest.raises(CodecError):
            enc(float("nan"), DataType.bool)

    def test_string_basic(self):
        regs = enc("AB", DataType.string, length=2)
        assert regs == [0x4142, 0x0000]
        assert dec(regs, DataType.string, length=2) == "AB"

    def test_string_truncate_and_unicode(self):
        assert enc("ABC", DataType.string, length=1) == [0x4142]
        regs = enc("Привет", DataType.string, length=10)
        assert dec(regs, DataType.string, length=10) == "Привет"

    def test_string_full_width_without_zero(self):
        regs = enc("ABCD", DataType.string, length=2)
        assert regs == [0x4142, 0x4344]
        assert dec(regs, DataType.string, length=2) == "ABCD"

    def test_string_orders(self):
        regs_dcba = enc("AB", DataType.string, WordOrder.DCBA, length=2)
        assert regs_dcba == [0x0000, 0x4241]
        assert dec(regs_dcba, DataType.string, WordOrder.DCBA, length=2) == "AB"
        assert enc("ABCD", DataType.string, WordOrder.CDAB, length=2) == [0x4344, 0x4142]
        assert enc("ABCD", DataType.string, WordOrder.BADC, length=2) == [0x4241, 0x4443]


class TestInvalidMarker:
    """Маркер недостоверного значения, записываемый при плохом качестве."""

    def test_float_and_double_are_positive_infinity(self):
        for dtype in (DataType.float, DataType.double):
            for order in WordOrder:
                regs = encode_invalid(dtype, order)
                val = decode_registers(regs, dtype, order)
                assert math.isinf(val) and val > 0
        assert encode_invalid(DataType.float, WordOrder.ABCD) == [0x7F80, 0x0000]
        assert encode_invalid(DataType.double, WordOrder.ABCD) == [0x7FF0, 0, 0, 0]

    @pytest.mark.parametrize(
        "dtype,maximum",
        [
            (DataType.int16, 32767),
            (DataType.uint16, 65535),
            (DataType.int32, 2147483647),
            (DataType.uint32, 4294967295),
            (DataType.int64, 9223372036854775807),
            (DataType.uint64, 18446744073709551615),
        ],
    )
    def test_integer_types_decode_to_maximum(self, dtype, maximum):
        for order in WordOrder:
            regs = encode_invalid(dtype, order)
            assert decode_registers(regs, dtype, order) == maximum

    def test_bool_and_string(self):
        for order in WordOrder:
            assert encode_invalid(DataType.bool, order) == [0xFFFF]
        assert encode_invalid(DataType.string, length=1) == [0xFFFF]
        assert encode_invalid(DataType.string, length=4) == [0xFFFF] * 4


class TestErrors:
    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), "abc", None, [1]])
    def test_bad_numbers(self, value):
        with pytest.raises(CodecError):
            enc(value, DataType.int16)

    def test_nan_float_rejected(self):
        with pytest.raises(CodecError):
            enc(float("nan"), DataType.float)

    def test_float_overflow(self):
        with pytest.raises(CodecError):
            enc(1e40, DataType.float)
        with pytest.raises(CodecError):
            enc(3.4e38, DataType.float, gain=10.0)

    def test_double_large_ok(self):
        regs = enc(1e300, DataType.double)
        assert dec(regs, DataType.double) == 1e300

    def test_float_precision(self):
        regs = enc(0.1, DataType.float)
        assert dec(regs, DataType.float) == pytest.approx(0.1, rel=1e-6)

    def test_decode_wrong_count(self):
        with pytest.raises(CodecError):
            dec([1], DataType.float)

    def test_numeric_string_accepted(self):
        assert enc("12.5", DataType.int16) == [13]
        assert enc("100,5", DataType.int16) == [101]
