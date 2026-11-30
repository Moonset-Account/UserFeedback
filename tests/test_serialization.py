"""序列化/反序列化与填充屏蔽测试。"""

import math
import struct
import unittest

from framebridge.abi import north_abi, south_abi
from framebridge.encode import (
    serialize,
    deserialize,
    mask_padding,
    equal_values,
    int_range,
)
from framebridge.types import (
    i8,
    i16,
    i32,
    i64,
    u8,
    u16,
    u32,
    u64,
    f32,
    f64,
    Array,
    Struct,
)

NORTH = north_abi()
SOUTH = south_abi()


class TestScalarSerialization(unittest.TestCase):
    def test_int_roundtrip_signed_unsigned(self):
        for t, vals in (
            (i8, [-128, -1, 0, 127]),
            (u8, [0, 255]),
            (i16, [-32768, 32767]),
            (u16, [0, 65535]),
            (i32, [-(2**31), 2**31 - 1]),
            (u32, [0, 2**32 - 1]),
            (i64, [-(2**63), 2**63 - 1]),
            (u64, [0, 2**64 - 1]),
        ):
            for abi in (NORTH, SOUTH):
                for v in vals:
                    raw = serialize(t, v, abi)
                    self.assertEqual(len(raw), t.size)
                    self.assertEqual(deserialize(t, raw, abi), v)

    def test_out_of_range_rejected(self):
        with self.assertRaises(OverflowError):
            serialize(u8, 256, NORTH)
        with self.assertRaises(OverflowError):
            serialize(i8, -129, NORTH)
        self.assertEqual(int_range(u32), (0, 2**32 - 1))

    def test_endian_changes_byte_order_only(self):
        raw_le = serialize(i32, 0x01020304, NORTH)
        raw_be = serialize(i32, 0x01020304, SOUTH)
        self.assertEqual(raw_le, b"\x04\x03\x02\x01")
        self.assertEqual(raw_be, b"\x01\x02\x03\x04")
        self.assertEqual(deserialize(i32, raw_le, NORTH), 0x01020304)
        self.assertEqual(deserialize(i32, raw_be, SOUTH), 0x01020304)

    def test_float_bit_patterns(self):
        for t, v in ((f32, 1.5), (f64, math.pi), (f64, -0.0)):
            for abi in (NORTH, SOUTH):
                raw = serialize(t, v, abi)
                got = deserialize(t, raw, abi)
                self.assertEqual(struct.pack(">d", float(got)),
                                 struct.pack(">d", float(v)))

    def test_nan_equality_is_bitwise(self):
        nan1 = struct.unpack("<f", struct.pack("<f", float("nan")))[0]
        nan2 = nan1
        self.assertTrue(equal_values(f32, nan1, nan2))
        self.assertFalse(equal_values(f64, 0.0, -0.0))


class TestAggregateSerialization(unittest.TestCase):
    def setUp(self):
        # i8@0, i32@4, i64@8 -> 16 字节，1..3 为填充
        self.s = Struct("S", [("a", i8), ("b", i32), ("c", i64)])
        self.val = {"a": 7, "b": 0x11223344, "c": 0x5566778899AABBCC}

    def test_roundtrip_preserves_named_fields(self):
        for abi in (NORTH, SOUTH):
            raw = serialize(self.s, self.val, abi)
            self.assertEqual(len(raw), 16)
            got = deserialize(self.s, raw, abi)
            self.assertEqual(got, self.val)

    def test_padding_bytes_are_zero_on_serialize(self):
        raw = serialize(self.s, self.val, NORTH)
        self.assertEqual(raw[1:4], b"\x00\x00\x00")

    def test_padding_ignored_in_comparison(self):
        raw = bytearray(serialize(self.s, self.val, NORTH))
        # 手工污染填充字节
        raw[1], raw[2], raw[3] = 0xAB, 0xCD, 0xEF
        # 原始字段字节未受影响 -> 逻辑值仍相等
        got = deserialize(self.s, bytes(raw), NORTH)
        self.assertTrue(equal_values(self.s, got, self.val))
        # 但原始字节串不同，掩码后相同
        self.assertNotEqual(bytes(raw), serialize(self.s, self.val, NORTH))
        self.assertEqual(
            mask_padding(self.s, bytes(raw)),
            mask_padding(self.s, serialize(self.s, self.val, NORTH)),
        )

    def test_field_adjacent_to_padding_is_kept(self):
        # 修改与填充相邻的字段 b，值必须变化，证明字段没有被掩码误伤
        v2 = dict(self.val)
        v2["b"] = 0x00000001
        self.assertFalse(equal_values(self.s, self.val, v2))

    def test_array_of_struct_roundtrip(self):
        point = Struct("Point", [("x", i32), ("y", i32)])
        arr = Array(point, 3)
        val = [{"x": 1, "y": 2}, {"x": -3, "y": 4}, {"x": 5, "y": -6}]
        for abi in (NORTH, SOUTH):
            raw = serialize(arr, val, abi)
            self.assertEqual(deserialize(arr, raw, abi), val)
            self.assertEqual(len(raw), 24)

    def test_nested_struct_roundtrip_big_endian(self):
        inner = Struct("Inner", [("k", u16), ("v", u32)])  # 2 + 2pad + 4 = 8
        outer = Struct("Outer", [("tag", i8), ("inner", inner)])  # 1+3pad+8 = 12
        val = {"tag": 9, "inner": {"k": 0xCAFE, "v": 0x0BADF00D}}
        raw = serialize(outer, val, SOUTH)
        self.assertEqual(raw[0], 9)
        self.assertEqual(raw[1:4], b"\x00\x00\x00")
        self.assertEqual(raw[4:6], b"\xCA\xFE")
        self.assertEqual(raw[8:12], b"\x0B\xAD\xF0\x0D")
        self.assertEqual(deserialize(outer, raw, SOUTH), val)

    def test_shape_checks(self):
        with self.assertRaises(TypeError):
            serialize(i32, "nope", NORTH)
        with self.assertRaises(ValueError):
            serialize(Array(i32, 2), [1], NORTH)
        with self.assertRaises(ValueError):
            serialize(self.s, {"a": 1, "b": 2}, NORTH)  # 缺 c


if __name__ == "__main__":
    unittest.main()
