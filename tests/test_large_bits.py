"""大坐标位宽 + 稀疏目录的求交与规划测试。

键空间随位宽指数增长（B=40 时一维键宽 80 位），不可能逐键枚举；
规划必须沿非空键段与四叉树求交，递归在不相交处剪枝。
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.catalog import Segment  # noqa: E402
from quadkey_planner.geometry import Rectangle  # noqa: E402
from quadkey_planner.morton import cell_at, decode, encode  # noqa: E402
from quadkey_planner.planner import plan_rectangle_union  # noqa: E402


class TestLargeBitsSparseCatalog(unittest.TestCase):
    BITS = 40

    def setUp(self):
        self.big = (1 << self.BITS) - 1
        # 两个相距极远的坐标点，各自落在一个稀疏键段里
        self.p1 = (3, 5)
        self.p2 = (self.big - 1, self.big - 2)
        self.k1 = encode(*self.p1)
        self.k2 = encode(*self.p2)
        self.assertGreater(self.k2 - self.k1, 1 << 60)
        self.segments = [
            Segment(self.k1 - 2, self.k1 + 2, page=0, read_cost=7),
            Segment(self.k2 - 2, self.k2 + 2, page=1, read_cost=9),
        ]
        self.rects = [
            Rectangle(self.p1[0], self.p1[1], self.p1[0] + 1, self.p1[1] + 1),
            Rectangle(self.p2[0], self.p2[1], self.p2[0] + 1, self.p2[1] + 1),
        ]

    def test_runs_fast_without_enumerating_keyspace(self):
        t0 = time.perf_counter()
        plan = plan_rectangle_union(
            self.BITS, self.rects, self.segments, 4, 3
        )
        dt = time.perf_counter() - t0
        self.assertTrue(plan.feasible)
        # 递归沿两个稀疏段求交，耗时与位宽基本无关
        self.assertLess(dt, 1.0)
        # 两个必中点都被覆盖
        self.assertEqual(plan.required_keys, 2)
        for key in (self.k1, self.k2):
            self.assertTrue(any(p.lo <= key <= p.hi for p in plan.prefixes))
        # 前缀互不重叠
        for i, a in enumerate(plan.prefixes):
            for b in plan.prefixes[i + 1:]:
                self.assertTrue(a.hi < b.lo or b.hi < a.lo)

    def test_decode_roundtrip_at_large_coordinates(self):
        self.assertEqual(decode(self.k1), self.p1)
        self.assertEqual(decode(self.k2), self.p2)

    def test_two_pages_both_charged_but_single_launch_each(self):
        plan = plan_rectangle_union(
            self.BITS, self.rects, self.segments, 4, 3
        )
        self.assertEqual(set(plan.pages), {0, 1})
        self.assertEqual(plan.page_cost, 16)  # 7 + 9，各页一次
        # 费用明细自洽
        self.assertEqual(
            plan.total_cost, plan.page_cost + plan.launch_cost
        )

    def test_tight_k_uses_root(self):
        # K=1 时只能根扫描；仍可行，且只碰到两个稀疏页
        plan = plan_rectangle_union(
            self.BITS, self.rects, self.segments, 1, 3
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.prefixes), 1)
        self.assertEqual(plan.prefixes[0].level, 0)
        self.assertEqual(set(plan.pages), {0, 1})

    def test_sparse_segments_far_from_rectangle(self):
        # 稀疏段在键空间另一端，与矩形没有任何键相交
        far_segments = [
            Segment(self.k2, self.k2, page=0, read_cost=5),
        ]
        near_rect = [Rectangle(0, 0, 1, 1)]
        plan = plan_rectangle_union(
            self.BITS, near_rect, far_segments, 4, 2
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.prefixes, ())
        self.assertEqual(plan.required_keys, 0)

    def test_large_bits_cell_geometry(self):
        # 根单元覆盖整个 2B 位键空间，叶子单元是单个键
        root = cell_at(self.BITS, 0, 0)
        self.assertEqual(root.span, 1 << (2 * self.BITS))
        leaf = cell_at(self.BITS, self.BITS, self.k2)
        self.assertEqual((leaf.lo, leaf.hi), (self.k2, self.k2))


if __name__ == "__main__":
    unittest.main()
