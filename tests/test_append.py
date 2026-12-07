import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitplane import BitPlaneColumn, BitPlaneTable, WORD_BITS  # noqa: E402


class TestAppendAndRead(unittest.TestCase):
    def test_roundtrip_small(self):
        col = BitPlaneColumn("x", width=8)
        data = [0, 1, -1, 127, -128, None, 42, -42]
        col.append(data)
        self.assertEqual(col.to_list(), data)
        self.assertEqual(col.row_count, len(data))
        self.assertEqual(col.block_count, 1)

    def test_widths(self):
        for width in (8, 16, 32, 64):
            col = BitPlaneColumn("x", width=width)
            lo, hi = -(1 << (width - 1)), (1 << (width - 1)) - 1
            col.append([lo, hi, 0, -1, None])
            self.assertEqual(col.to_list(), [lo, hi, 0, -1, None])

    def test_out_of_range_rejected_and_atomic(self):
        col = BitPlaneColumn("x", width=8)
        col.append([1, 2])
        with self.assertRaises(OverflowError):
            col.append([3, 128])
        self.assertEqual(col.row_count, 2)
        self.assertEqual(col.to_list(), [1, 2])

    def test_invalid_width(self):
        with self.assertRaises(ValueError):
            BitPlaneColumn("x", width=12)

    def test_block_boundary_partial_last_block(self):
        # More than one machine word of rows, last block partially filled.
        n = WORD_BITS * 2 + 7
        col = BitPlaneColumn("x", width=16)
        data = [i - n // 2 for i in range(n)]
        stats = col.append(data)
        self.assertEqual(col.block_count, 3)
        self.assertEqual(stats.touched_blocks, 3)
        self.assertEqual(stats.written_blocks, 3)
        self.assertEqual(col.to_list(), data)
        # Lane 63 of block 0 and lane 0 of block 1 are independent.
        self.assertEqual(col.get(WORD_BITS - 1), data[WORD_BITS - 1])
        self.assertEqual(col.get(WORD_BITS), data[WORD_BITS])

    def test_table_append_dict_and_tuple(self):
        t = BitPlaneTable([("a", 8), ("b", 16)])
        t.append([{"a": 1, "b": -2}, {"a": None, "b": 300}])
        t.append([(5, -6)])
        self.assertEqual(t.columns["a"].to_list(), [1, None, 5])
        self.assertEqual(t.columns["b"].to_list(), [-2, 300, -6])

    def test_table_append_validates_every_column(self):
        t = BitPlaneTable([("a", 8), ("b", 8)])
        t.append([(1, 2)])
        with self.assertRaises(OverflowError):
            t.append([(3, 200)])
        self.assertEqual(t.row_count, 1)


if __name__ == "__main__":
    unittest.main()
