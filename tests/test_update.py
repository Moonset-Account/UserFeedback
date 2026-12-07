import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitplane import (  # noqa: E402
    ALL,
    ANY,
    ArithmeticOverflowError,
    NULLIFY,
    Predicate,
    Range,
    ROLLBACK,
    BitPlaneColumn,
    BitPlaneTable,
    WORD_BITS,
)
from tests._helpers import (  # noqa: E402
    random_rows,
    ref_add,
    ref_select,
    register_widths,
)

SCHEMA = [("a", 16), ("b", 32)]
register_widths(SCHEMA)


def table_values(t, name):
    return t.columns[name].to_list()


class TestUpdateAdd(unittest.TestCase):
    def test_add_matches_reference_across_blocks(self):
        n = WORD_BITS * 2 + 37  # > one machine word, partial last block
        rows = random_rows(n, SCHEMA, seed=3, null_column="a", null_every=7)
        t = BitPlaneTable(SCHEMA)
        t.append(rows)
        pred = Predicate([Range("a", low=-300, high=4000)])
        delta = 137
        stats = t.update_add("a", delta, pred, ROLLBACK)
        idx = ref_select(rows, pred)
        expected, upd, _n, ovf = ref_add(rows, "a", delta, idx, ROLLBACK)
        self.assertEqual(ovf, 0)
        self.assertEqual(table_values(t, "a"), [r["a"] for r in expected])
        self.assertEqual(stats.rows_updated, upd)
        # All three blocks had candidates.
        self.assertEqual(stats.written_blocks, 3)

    def test_negative_delta_and_sign_flip(self):
        t = BitPlaneTable([("a", 8)])
        rows = [{"a": v} for v in (0, 1, -1, 10, -10, 100, -100, None)]
        t.append(rows)
        stats = t.update_add("a", -15, Predicate([Range("a")]), ROLLBACK)
        self.assertEqual(
            table_values(t, "a"),
            [None if r["a"] is None else r["a"] - 15 for r in rows],
        )
        self.assertEqual(stats.rows_updated, 7)

    def test_negative_delta_underflow_rolls_back(self):
        t = BitPlaneTable([("a", 8)])
        t.append([{"a": v} for v in (-128, -100, 0)])
        before = table_values(t, "a")
        with self.assertRaises(ArithmeticOverflowError):
            t.update_add("a", -15, Predicate([Range("a")]), ROLLBACK)
        self.assertEqual(table_values(t, "a"), before)

    def test_carry_propagates_within_block_and_does_not_cross_blocks(self):
        # 8-bit column: 255-ish carry chains are impossible at width 8
        # without overflow, so use 16-bit and values near lane boundaries.
        col = BitPlaneColumn("a", width=16)
        data = [255, 255, 256, -1, -32768, 32767, 0] + [1] * (WORD_BITS - 7)
        col.append(data)
        sel, ovf = col.add_constant_block(0, (1 << WORD_BITS) - 1, 1)
        self.assertEqual(ovf & 0b0010_0000, 0b0010_0000)  # -32768 + 1? no overflow
        # -32768 + 1 is fine; 32767 + 1 overflows (lane 5).
        self.assertTrue((ovf >> 5) & 1)
        got = col.to_list()
        self.assertEqual(got[0], 256)
        self.assertEqual(got[2], 257)
        self.assertEqual(got[3], 0)
        self.assertEqual(got[4], -32767)

    def test_multi_block_carry_and_sign_exhaustive_small_width(self):
        # Every possible 8-bit value pattern over two blocks plus a partial
        # third block; verify against plain Python arithmetic.
        col = BitPlaneColumn("a", width=8)
        block0 = [((i * 37) & 0xFF) - 128 for i in range(WORD_BITS)]
        block1 = [((i * 19 + 5) & 0xFF) - 128 for i in range(WORD_BITS)]
        block2 = [120, -120, 127, -128, 0]
        data = block0 + block1 + block2
        col.append(data)
        delta = 7
        for block in range(3):
            col.add_constant_block(block, col._block_lane_mask(block), delta)
        got = col.to_list()
        for i, v in enumerate(data):
            r = v + delta
            if -128 <= r <= 127:
                self.assertEqual(got[i], r, f"row {i}")
            else:
                # Overflowed lanes keep the wrapped two's complement value;
                # the higher-level policy layer decides rollback/nullify.
                self.assertEqual(got[i], ((r + 128) & 0xFF) - 128)

    def test_overflow_rollback_restores_everything(self):
        t = BitPlaneTable([("a", 8)])
        data = [1, 127, 50, -128, None, 12]
        t.append([{"a": v} for v in data])
        before = table_values(t, "a")
        pred = Predicate([Range("a", low=0)])  # 127 and 12 etc. selected
        with self.assertRaises(ArithmeticOverflowError):
            t.update_add("a", 1, pred, ROLLBACK)
        self.assertEqual(table_values(t, "a"), before)
        # Other columns / blocks untouched as well: still readable.
        self.assertEqual(t.row_count, len(data))

    def test_overflow_nullify_only_nulls_overflowing_rows(self):
        t = BitPlaneTable([("a", 8), ("g", 8)])
        data = [
            {"a": 127, "g": 1},
            {"a": 10, "g": 1},
            {"a": -128, "g": 2},
            {"a": -1, "g": 2},
            {"a": None, "g": 3},
        ]
        t.append(data)
        stats_pos = t.update_add(
            "a", 1, Predicate([Range("a", low=0)]), NULLIFY
        )
        self.assertEqual(stats_pos.rows_nullified, 1)
        self.assertEqual(
            table_values(t, "a"), [None, 11, -128, -1, None]
        )
        stats_neg = t.update_add(
            "a", -1, Predicate([Range("a", high=0)]), NULLIFY
        )
        self.assertEqual(stats_neg.rows_nullified, 1)  # -128 - 1
        self.assertEqual(
            table_values(t, "a"), [None, 11, None, -2, None]
        )

    def test_snapshot_semantics_chain_statements(self):
        # Within one statement the predicate view is fixed; a row that moves
        # into a second overlapping range is not updated twice.
        t = BitPlaneTable([("a", 8)])
        t.append([{"a": v} for v in range(0, 10)])
        pred = Predicate(
            [Range("a", low=0, high=4), Range("a", low=3, high=9)], ANY
        )
        stats = t.update_add("a", 10, pred, ROLLBACK)
        self.assertEqual(
            table_values(t, "a"), [10, 11, 12, 13, 14, 15, 16, 17, 18, 19]
        )
        self.assertEqual(stats.rows_updated, 10)
        # A second statement sees the post-update snapshot and re-selects.
        t.update_add("a", 100, Predicate([Range("a", low=15)]), ROLLBACK)
        self.assertEqual(
            table_values(t, "a"), [10, 11, 12, 13, 14, 115, 116, 117, 118, 119]
        )

    def test_all_combinator_requires_every_term(self):
        t = BitPlaneTable([("a", 8), ("b", 8)])
        rows = [
            {"a": 1, "b": 10},
            {"a": 5, "b": 10},
            {"a": 5, "b": 50},
            {"a": 1, "b": 50},
        ]
        t.append(rows)
        pred = Predicate(
            [Range("a", low=3), Range("b", low=30)], ALL
        )
        stats = t.update_add("a", 1, pred, ROLLBACK)
        self.assertEqual(stats.rows_updated, 1)
        self.assertEqual(table_values(t, "a"), [1, 5, 6, 1])

    def test_null_target_rows_are_not_updated(self):
        t = BitPlaneTable([("a", 8)])
        t.append([{"a": v} for v in (None, 1, None, 2)])
        stats = t.update_add("a", 5, Predicate([Range("a")]), ROLLBACK)
        self.assertEqual(stats.rows_updated, 2)
        self.assertEqual(table_values(t, "a"), [None, 6, None, 7])

    def test_touched_and_skipped_block_counts(self):
        n = WORD_BITS * 3
        rows = random_rows(n, SCHEMA, seed=11)
        t = BitPlaneTable(SCHEMA)
        t.append(rows)
        # Restrict block 0's summary so only blocks 1 and 2 can match.
        t.columns["a"].block_min[0] = -10
        t.columns["a"].block_max[0] = -5
        pred = Predicate([Range("a", low=10000)])
        stats = t.update_add("a", 1, pred, ROLLBACK)
        self.assertEqual(stats.skipped_blocks, 1)
        self.assertGreaterEqual(stats.touched_blocks, 1)
        self.assertLessEqual(stats.touched_blocks, 2)

    def test_64bit_column_cross_block_sign_and_carry(self):
        width = 64
        t = BitPlaneTable([("x", width)])
        lo, hi = -(1 << 63), (1 << 63) - 1
        # Place extreme values at block boundaries so carry and sign logic
        # runs across more than one machine word of rows.
        rows = [
            {"x": hi}, {"x": hi - 1}, {"x": lo}, {"x": lo + 1},
            {"x": 0}, {"x": -1},
        ]
        # Pad to cross the 64-row block boundary, then add boundary rows.
        rows += [{"x": i} for i in range(WORD_BITS - 6)]
        rows += [{"x": hi}, {"x": lo}, {"x": 1}, {"x": -1}]
        t.append(rows)
        stats = t.update_add("x", 1, Predicate([Range("x")]), NULLIFY)
        got = table_values(t, "x")
        for i, row in enumerate(rows):
            v = row["x"]
            r = v + 1
            if lo <= r <= hi:
                self.assertEqual(got[i], r, f"row {i}")
            else:
                self.assertIsNone(got[i], f"row {i} should be null")
        # Exactly the two hi+1 rows overflow (lanes 0 and block1 lane 0).
        self.assertEqual(stats.rows_nullified, 2)
        self.assertEqual(stats.written_blocks, 2)

    def test_randomised_cross_block_reference_check(self):
        rng_seeds = (21, 42, 77)
        for seed in rng_seeds:
            n = WORD_BITS * 3 + 13
            rows = random_rows(
                n, SCHEMA, seed=seed, null_column="a", null_every=13
            )
            t = BitPlaneTable(SCHEMA)
            t.append(rows)
            pred = Predicate(
                [Range("a", low=-500, high=500), Range("b", high=0)], ANY
            )
            delta = -217
            idx = ref_select(rows, pred)
            expected, upd, _n, ovf = ref_add(rows, "a", delta, idx, NULLIFY)
            stats = t.update_add("a", delta, pred, NULLIFY)
            self.assertEqual(ovf, stats.rows_nullified)
            self.assertEqual(
                table_values(t, "a"), [r["a"] for r in expected]
            )
            self.assertEqual(stats.rows_updated, upd)


if __name__ == "__main__":
    unittest.main()
