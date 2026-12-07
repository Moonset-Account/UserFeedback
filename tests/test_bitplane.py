import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitplane import (  # noqa: E402
    NULLIFY,
    Predicate,
    Range,
    BitPlaneColumn,
    BitPlaneTable,
    WORD_BITS,
)


class TestBitPlaneLayout(unittest.TestCase):
    def test_planes_store_two_complement_bits(self):
        col = BitPlaneColumn("x", width=8)
        col.append([5, -3])  # 0b00000101 and 0b11111101
        # Lane 0 holds 5, lane 1 holds -3.
        self.assertEqual(col.planes[0][0], 0b11)  # bit0: 1,1
        self.assertEqual(col.planes[1][0], 0b00)  # bit1: 0,0
        self.assertEqual(col.planes[2][0], 0b11)  # bit2: 1,1
        for b in range(3, 7):  # bits 3..6: 0,1
            self.assertEqual(col.planes[b][0], 0b10, f"plane {b}")
        self.assertEqual(col.planes[7][0], 0b10)  # sign: 0,1
        self.assertEqual(col.null_words[0], 0)

    def test_null_bitmap(self):
        col = BitPlaneColumn("x", width=8)
        col.append([1, None, 2, None])
        self.assertEqual(col.null_words[0], 0b1010)
        self.assertEqual(col.to_list(), [1, None, 2, None])

    def test_word_spanning_rows_land_in_different_blocks(self):
        col = BitPlaneColumn("x", width=8)
        col.append(list(range(65)))
        self.assertEqual(col.block_count, 2)
        self.assertEqual(col.get(63), 63)
        self.assertEqual(col.get(64), 64)
        # Second block has exactly one live lane; higher lanes read as no row.
        self.assertEqual(col._block_lane_mask(1), 1)
        self.assertEqual(col._block_lane_mask(0), (1 << 64) - 1)

    def test_partial_block_selection_ignores_dead_lanes(self):
        col = BitPlaneColumn("x", width=16)
        col.append([-1, 0, 1])  # single partial block
        mask = col.range_mask(0, Range("x", low=0))
        # Rows 1 (0) and 2 (1) qualify; row 0 (-1) and dead lanes do not.
        self.assertEqual(mask, 0b110)

    def test_interleaved_updates_on_one_column(self):
        # Two statements with overlapping predicates: the second statement
        # sees the first statement's result, but inside each statement rows
        # move at most once.
        t = BitPlaneTable([("x", 16)])
        t.append([{"x": v} for v in (0, 10, 20, 30, 40)])
        # Statement 1 selects 10,20,30,40 and adds 5.
        t.update_add("x", 5, Predicate([Range("x", low=10)]))
        # Statement 2 snapshot is [0,15,25,35,45]; high<=20 picks 0 and 15.
        t.update_add("x", -7, Predicate([Range("x", high=20)]))
        self.assertEqual(t.columns["x"].to_list(), [-7, 8, 25, 35, 45])

    def test_interleaved_nullify_then_ranges_skip_nulls(self):
        t = BitPlaneTable([("x", 8)])
        t.append([{"x": v} for v in (127, 1, 127)])
        # +1 nullifies both 127 rows; the surviving 1 becomes 2.
        t.update_add("x", 1, Predicate([Range("x")]), NULLIFY)
        # The second statement only sees the single surviving row.
        stats = t.update_add("x", 10, Predicate([Range("x")]))
        self.assertEqual(stats.rows_updated, 1)
        self.assertEqual(t.columns["x"].to_list(), [None, 12, None])
        sums, _ = t.group_sum("x", "x")
        self.assertEqual(sums, {12: 12})

    def test_standalone_column_block_add_and_overflow_mask(self):
        values = [127, 126, -128, -127, 0]

        col = BitPlaneColumn("p", width=8)
        col.append(values)
        _updated, ovf_pos = col.add_constant_block(0, 0b11111, 1)
        self.assertEqual(ovf_pos, 0b00001)  # lane 0: 127 + 1
        self.assertEqual(col.to_list(), [-128, 127, -127, -126, 1])

        col2 = BitPlaneColumn("m", width=8)
        col2.append(values)
        _updated, ovf_neg = col2.add_constant_block(0, 0b11111, -1)
        self.assertEqual(ovf_neg, 0b00100)  # lane 2: -128 - 1
        col2.set_null(0, ovf_neg)
        self.assertEqual(col2.to_list(), [126, 125, None, -128, -1])

    def test_delta_out_of_width_rejected(self):
        col = BitPlaneColumn("x", width=8)
        col.append([1])
        with self.assertRaises(OverflowError):
            col.add_constant_block(0, 1, 128)

    def test_stats_count_touched_blocks_on_append_across_boundary(self):
        col = BitPlaneColumn("x", width=8)
        stats = col.append([0] * (WORD_BITS + 1))
        self.assertEqual(stats.touched_blocks, 2)
        self.assertEqual(stats.written_blocks, 2)
        self.assertEqual(stats.rows_updated, WORD_BITS + 1)


if __name__ == "__main__":
    unittest.main()
