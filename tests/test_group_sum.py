import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitplane import (  # noqa: E402
    NULLIFY,
    Predicate,
    Range,
    BitPlaneTable,
    WORD_BITS,
)
from tests._helpers import random_rows, ref_group_sum, register_widths  # noqa: E402

SCHEMA = [("v", 32), ("g", 8)]
register_widths(SCHEMA)


class TestGroupSum(unittest.TestCase):
    def test_basic_groups(self):
        t = BitPlaneTable(SCHEMA)
        rows = [
            {"v": 10, "g": 1},
            {"v": -3, "g": 1},
            {"v": 7, "g": 2},
            {"v": -7, "g": 2},
            {"v": 100, "g": 3},
        ]
        t.append(rows)
        result, stats = t.group_sum("v", "g")
        self.assertEqual(result, {1: 7, 2: 0, 3: 100})
        self.assertEqual(stats.touched_blocks, 1)

    def test_null_values_excluded_all_null_group_is_none(self):
        t = BitPlaneTable(SCHEMA)
        rows = [
            {"v": None, "g": 9},
            {"v": None, "g": 9},
            {"v": 4, "g": 1},
            {"v": None, "g": 2},
        ]
        t.append(rows)
        result, _ = t.group_sum("v", "g")
        self.assertIsNone(result[9])
        self.assertIsNone(result[2])
        self.assertEqual(result[1], 4)

    def test_null_group_key_rows_ignored(self):
        t = BitPlaneTable(SCHEMA)
        t.append(
            [
                {"v": 5, "g": 1},
                {"v": 99, "g": None},
                {"v": -2, "g": 1},
            ]
        )
        result, _ = t.group_sum("v", "g")
        self.assertEqual(result, {1: 3})
        self.assertNotIn(None, result)

    def test_cross_block_exact_sum_matches_reference(self):
        n = WORD_BITS * 3 + 23
        rows = random_rows(n, SCHEMA, seed=5, null_column="v", null_every=9)
        # Restrict group keys to a handful so groups span block boundaries.
        for i, row in enumerate(rows):
            row["g"] = (i % 5) - 2
        t = BitPlaneTable(SCHEMA)
        t.append(rows)
        result, stats = t.group_sum("v", "g")
        self.assertEqual(result, ref_group_sum(rows, "v", "g"))
        self.assertEqual(stats.touched_blocks, 4)

    def test_exact_sum_beyond_64_bit_range(self):
        # With a 64-bit column a handful of positive values already sum
        # beyond the signed 64-bit range; Python ints keep the total exact.
        t = BitPlaneTable([("v", 64), ("g", 8)])
        big = (1 << 62) - 1  # 4611686018427387903
        count = 5
        rows = [{"v": big, "g": 1} for _ in range(count)]
        t.append(rows)
        result, stats = t.group_sum("v", "g")
        self.assertEqual(result[1], big * count)
        self.assertGreater(result[1], (1 << 63) - 1)
        self.assertEqual(stats.touched_blocks, 1)

    def test_exact_sum_many_blocks_beyond_machine_width(self):
        # A 64-bit column summed over several 64-row blocks exceeds the
        # signed 64-bit range while each block's own values stay valid.
        t64 = BitPlaneTable([("w", 64), ("g", 8)])
        huge = (1 << 62) - 1
        n64 = 200  # 4 blocks; total ~9.2e20 > 2**63
        t64.append([{"w": huge, "g": 7} for _ in range(n64)])
        r64, s64 = t64.group_sum("w", "g")
        self.assertEqual(r64[7], huge * n64)
        self.assertGreater(r64[7], (1 << 63) - 1)
        self.assertEqual(s64.touched_blocks, (n64 + 63) // 64)

    def test_exact_sum_many_blocks_beyond_double_precision(self):
        # Many 32-bit rows across thousands of blocks give a total beyond
        # double precision (2**53), proving exact integer accumulation.
        t32 = BitPlaneTable([("v", 32), ("g", 8)])
        big = (1 << 31) - 1
        # 4.2e9 * ~2.1e9 > 9.007e15 (2**53); use ~70k blocks worth of rows.
        count = 4_500_000
        t32.append([{"v": big, "g": 1} for _ in range(count)])
        result, stats = t32.group_sum("v", "g")
        self.assertEqual(result[1], big * count)
        self.assertGreater(result[1], (1 << 53) + 1)
        self.assertEqual(stats.touched_blocks, (count + 63) // 64)

    def test_group_sum_spans_many_blocks_quick(self):
        # Fast cross-block check with ordinary 32-bit rows and several keys.
        t = BitPlaneTable([("v", 32), ("g", 8)])
        n = WORD_BITS * 5 + 30
        rows = []
        for i in range(n):
            rows.append({"v": (i % 97) - 48, "g": i % 4})
        t.append(rows)
        result, stats = t.group_sum("v", "g")
        self.assertEqual(result, ref_group_sum(rows, "v", "g"))
        self.assertEqual(stats.touched_blocks, 6)

    def test_sum_after_nullify_update(self):
        t = BitPlaneTable(SCHEMA)
        rows = [{"v": v, "g": 1} for v in (127, 10, 120, -128)]
        t.append(rows)
        t.update_add(
            "v", 1, Predicate([Range("v", low=0)]), NULLIFY
        )  # 127+1 overflows -> NULL
        result, _ = t.group_sum("v", "g")
        self.assertEqual(result[1], 11 + 121)


if __name__ == "__main__":
    unittest.main()
