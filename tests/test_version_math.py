"""VersionSpec 的长度/档位计算与边界。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from broadcast_planner import VersionSpec


class TestVersionMath(unittest.TestCase):
    def test_raw_length_is_header_plus_per_recipient_cost(self):
        v = VersionSpec("v", header_len=16, slot_cost=32, tiers=(128, 256), max_slots=8)
        self.assertEqual(v.required_length(1), 48)
        self.assertEqual(v.required_length(3), 112)
        self.assertEqual(v.required_length(0), 16)  # 公式本身允许 0，但发包至少 1 人

    def test_pad_to_shortest_tier_that_fits(self):
        # 需要 80：档 [64, 128, 256] -> 128
        v = VersionSpec("v", 16, 32, (64, 128, 256), 8)
        self.assertEqual(v.fitted_tier(2), 128)

    def test_exact_tier_boundary_uses_that_tier(self):
        # header=0 slot=10, k=2 -> 20，恰好等于档 20
        v = VersionSpec("v", 0, 10, (16, 20, 64), 8)
        self.assertEqual(v.fitted_tier(2), 20)
        # k=3 -> 30，最短可容纳档为 64
        self.assertEqual(v.fitted_tier(3), 64)

    def test_below_smallest_tier_still_pads_up(self):
        v = VersionSpec("v", 100, 1, (128, 256), 8)
        self.assertEqual(v.fitted_tier(1), 128)

    def test_over_largest_tier_returns_none(self):
        v = VersionSpec("v", 1000, 10, (128, 256), 2)
        self.assertIsNone(v.fitted_tier(1))  # need 1010 > 最大档 256

    def test_max_slots_hard_cap(self):
        v = VersionSpec("v", 0, 1, (1024,), max_slots=2)
        self.assertEqual(v.fitted_tier(2), 1024)
        self.assertIsNone(v.fitted_tier(3))
        self.assertIsNone(v.fitted_tier(0))

    def test_unsorted_and_duplicate_tiers_are_handled_by_library_normalization(self):
        # VersionSpec 方法本身遍历取最小合格档，乱序也正确
        v = VersionSpec("v", 0, 5, (512, 64, 256, 64), 8)
        self.assertEqual(v.fitted_tier(2), 64)  # need 10
        # k=40 超过 max_slots=8 -> None
        self.assertIsNone(v.fitted_tier(40))

    def test_zero_header_and_zero_slot_cost(self):
        v = VersionSpec("v", 0, 0, (32, 64), 16)
        for k in range(1, 17):
            self.assertEqual(v.fitted_tier(k), 32)


if __name__ == "__main__":
    unittest.main()
