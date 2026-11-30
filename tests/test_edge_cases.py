"""补充边界：零大小数组成员、栈块填充污染、深嵌套与布尔误传防护。"""

import unittest

from framebridge.abi import north_abi, south_abi
from framebridge.bridge import Bridge
from framebridge.encode import deserialize, decode_frame, encode_frame, equal_values, serialize
from framebridge.allocate import STACK, allocate, classify_parts
from framebridge.signature import Signature
from framebridge.types import (
    i8,
    i32,
    i64,
    u8,
    f32,
    Array,
    Struct,
    walk_leaf_ranges,
)

NORTH = north_abi()
SOUTH = south_abi()


class TestZeroSizeAndDeepNesting(unittest.TestCase):
    def test_empty_array_is_zero_size_and_partless(self):
        empty = Array(i32, 0)
        self.assertEqual(empty.size, 0)
        self.assertEqual(walk_leaf_ranges(empty), [])
        self.assertEqual(classify_parts(empty, NORTH), [])

    def test_empty_array_field_roundtrip_both_abis(self):
        empty = Array(i32, 0)
        s = Struct("WithEmpty", [("n", i8), ("e", empty), ("x", i64)])
        val = {"n": 5, "e": [], "x": 0x1122334455667788}
        for abi in (NORTH, SOUTH):
            raw = serialize(s, val, abi)
            self.assertEqual(len(raw), 16)
            self.assertTrue(equal_values(s, deserialize(s, raw, abi), val))

    def test_deep_nesting_roundtrip(self):
        leaf = Struct("Leaf", [("a", i32), ("b", f32)])
        mid = Struct("Mid", [("flag", u8), ("leaf", leaf)])
        root = Struct("Root", [("mids", Array(mid, 3)), ("total", i64)])
        val = {
            "mids": [
                {"flag": i, "leaf": {"a": 100 + i, "b": 0.25 * (i + 1)}}
                for i in range(3)
            ],
            "total": -(2**55),
        }
        result = Bridge(NORTH, SOUTH).round_trip(Signature([root]), [val])
        self.assertTrue(equal_values(root, result.logical_args[0], val))


class TestStackPaddingAndGuards(unittest.TestCase):
    def test_ninth_argument_lands_on_stack(self):
        sig = Signature([i64] * 9)
        values = [i + 1 for i in range(9)]
        plan = allocate(sig, NORTH)
        frame = encode_frame(plan, values)
        self.assertEqual(plan.entries[8].locs[0].kind, STACK)
        self.assertEqual(decode_frame(plan, frame), values)

    def test_garbage_in_stack_padding_does_not_corrupt_values(self):
        # 8 个 i64 占满北端整数槽，带尾填充的结构整组落栈
        s = Struct("Pad", [("a", i64), ("b", i8)])  # 16 字节，8..15 为尾填充
        sig = Signature([i64] * 8 + [s])
        values = [i for i in range(8)] + [{"a": 0x0102030405060708, "b": 99}]
        plan = allocate(sig, NORTH)
        frame = encode_frame(plan, values)
        entry = plan.entries[8]
        self.assertTrue(entry.on_stack_only)
        # 污染栈上第二块（i8 所在 8 字节块）的高位填充
        second = entry.locs[1]
        raw = bytearray(frame.stack.read(second.index, 8))
        raw[1:8] = b"\xAA" * 7
        frame.stack.write(second.index, bytes(raw))
        decoded = decode_frame(plan, frame)
        self.assertTrue(equal_values(s, decoded[8], values[8]))
        self.assertEqual(decoded[8]["b"], 99)
        # 直接读回受污染块：字段字节 b=99 仍在，高位填充被污染但不参与比较
        polluted = frame.stack.read(second.index, 8)
        self.assertEqual(polluted[0], 99)
        self.assertEqual(polluted[1:8], b"\xAA" * 7)

    def test_bool_is_rejected_as_scalar(self):
        with self.assertRaises(TypeError):
            serialize(i32, True, NORTH)

    def test_wrong_group_register_access_raises(self):
        from framebridge.frame import Frame
        frame = Frame.empty(NORTH)
        with self.assertRaises(ValueError):
            frame.regs_of("vector")
        with self.assertRaises(IndexError):
            frame.write_reg("int", NORTH.int_regs, b"\x00")


if __name__ == "__main__":
    unittest.main()
