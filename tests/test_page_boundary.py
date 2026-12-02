"""12 物理页上限的端到端边界测试。"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.catalog import Segment  # noqa: E402
from quadkey_planner.geometry import Rectangle  # noqa: E402
from quadkey_planner.morton import encode  # noqa: E402
from quadkey_planner.planner import plan_rectangle_union  # noqa: E402


class TestTwelvePageBoundary(unittest.TestCase):
    def test_twelve_distinct_pages(self):
        # B=3，键空间 64；12 个不相交键段各占一个物理页
        segs = [
            Segment(5 * i, 5 * i + 1, page=i, read_cost=i + 1)
            for i in range(12)
        ]
        # 矩形覆盖整个坐标空间，使所有段都含必中键
        rects = [Rectangle(0, 0, 8, 8)]
        t0 = time.perf_counter()
        plan = plan_rectangle_union(3, rects, segs, 12, 2)
        dt = time.perf_counter() - t0
        self.assertTrue(plan.feasible)
        self.assertEqual(set(plan.pages), set(range(12)))
        # 每个页各收一次费：1+2+...+12 = 78
        self.assertEqual(plan.page_cost, sum(range(1, 13)))
        self.assertLessEqual(len(plan.prefixes), 12)
        self.assertLess(dt, 2.0)
        # 费用自洽
        self.assertEqual(
            plan.total_cost,
            plan.page_cost + len(plan.prefixes) * 2,
        )

    def test_twelve_pages_same_physical_page_merges(self):
        # 12 个段全在同一物理页：页费只收一次（取最大）
        segs = [
            Segment(5 * i, 5 * i + 1, page=3, read_cost=i + 1)
            for i in range(12)
        ]
        rects = [Rectangle(0, 0, 8, 8)]
        plan = plan_rectangle_union(3, rects, segs, 12, 1)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.pages, (3,))
        self.assertEqual(plan.page_cost, 12)  # max read_cost


if __name__ == "__main__":
    unittest.main()
