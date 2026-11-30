"""类型树布局测试：对齐、嵌套、数组、填充位置。"""

import unittest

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
    walk_leaf_ranges,
    float_leaves,
)


class TestScalarLayout(unittest.TestCase):
    def test_scalar_size_and_alignment(self):
        for t, width in ((i8, 1), (i16, 2), (i32, 4), (i64, 8),
                         (u8, 1), (u16, 2), (u32, 4), (u64, 8),
                         (f32, 4), (f64, 8)):
            self.assertEqual(t.size, width)
            self.assertEqual(t.alignment, width)

    def test_bad_widths_rejected(self):
        from framebridge.types import Int, Float
        with self.assertRaises(ValueError):
            Int(3)
        with self.assertRaises(ValueError):
            Float(16)


class TestStructLayout(unittest.TestCase):
    def test_field_offsets_with_padding(self):
        # i8 在 0，i32 需要 4 对齐 -> 填充 1..3，i32 在 4..7，
        # i64 在 8..15，尾补到对齐 8 的整数倍（恰好 16）。
        s = Struct("S1", [("a", i8), ("b", i32), ("c", i64)])
        self.assertEqual(s.field("a").offset, 0)
        self.assertEqual(s.field("b").offset, 4)
        self.assertEqual(s.field("c").offset, 8)
        self.assertEqual(s.size, 16)
        self.assertEqual(s.alignment, 8)

    def test_tail_padding(self):
        # 两个 i64 后接 i8：16 + 1，尾补到 24
        s = Struct("S2", [("x", i64), ("y", i64), ("z", i8)])
        self.assertEqual(s.size, 24)
        self.assertEqual(s.alignment, 8)

    def test_nested_struct_offsets(self):
        inner = Struct("Inner", [("a", i32), ("b", i32)])  # size 8, align 4
        outer = Struct("Outer", [("flag", i8), ("inner", inner), ("last", i16)])
        # flag@0, 填充 1..3, inner@4..11, last@12..13, 尾补 -> 16
        self.assertEqual(outer.field("flag").offset, 0)
        self.assertEqual(outer.field("inner").offset, 4)
        self.assertEqual(outer.field("last").offset, 12)
        self.assertEqual(outer.size, 16)
        self.assertEqual(outer.alignment, 4)

    def test_array_layout(self):
        arr = Array(i32, 5)
        self.assertEqual(arr.size, 20)
        self.assertEqual(arr.alignment, 4)

        nested = Array(Struct("P", [("x", i64), ("y", i8)]), 3)
        # 元素大小 16（尾补），3 个 -> 48
        self.assertEqual(nested.element.size, 16)
        self.assertEqual(nested.size, 48)

    def test_leaf_walk_covers_named_fields_only(self):
        s = Struct("S", [("a", i8), ("b", i32), ("c", i64)])
        leaves = walk_leaf_ranges(s)
        self.assertEqual([off for off, _ in leaves], [0, 4, 8])
        self.assertEqual(sum(leaf.size for _, leaf in leaves), 1 + 4 + 8)
        self.assertLess(sum(leaf.size for _, leaf in leaves), s.size)

    def test_hfa_detection(self):
        hfa3 = Struct("V3", [("x", f32), ("y", f32), ("z", f32)])
        leaves = float_leaves(hfa3)
        self.assertIsNotNone(leaves)
        self.assertEqual(len(leaves), 3)

        mixed = Struct("M", [("x", f32), ("y", i32)])
        self.assertIsNone(float_leaves(mixed))

        arr = Array(f64, 4)
        self.assertEqual(len(float_leaves(arr)), 4)

        ints = Array(i32, 4)
        self.assertIsNone(float_leaves(ints))

    def test_empty_struct_rejected(self):
        with self.assertRaises(ValueError):
            Struct("Empty", [])

    def test_duplicate_field_names_allowed_as_storage(self):
        # 合成规则不强制字段名唯一，但按名访问取第一个匹配
        s = Struct("D", [("a", i32), ("a", i32)])
        self.assertEqual(len(s.fields), 2)
        self.assertEqual(s.field("a").offset, 0)


if __name__ == "__main__":
    unittest.main()
