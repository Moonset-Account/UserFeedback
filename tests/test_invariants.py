"""规划结果的结构与记账不变量测试（独立于随机暴力对照）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.catalog import (  # noqa: E402
    Segment,
    build_catalog,
    merge_intervals,
    overlap_length,
)
from quadkey_planner.geometry import Rectangle  # noqa: E402
from quadkey_planner.morton import decode, encode  # noqa: E402
from quadkey_planner.planner import plan_rectangle_union  # noqa: E402


class TestPlanInvariants(unittest.TestCase):
    LAUNCH = 3

    def _check_invariants(self, bits, rects, segs, plan):
        # 1. 前缀互不重叠（键区间不相交）
        ordered = sorted(plan.prefixes, key=lambda p: p.lo)
        for a, b in zip(ordered, ordered[1:]):
            self.assertLess(a.hi, b.lo)
        # 2. 每个前缀都是完整四叉层：区间长度为 4 的幂且按跨度对齐
        for p in plan.prefixes:
            span = p.hi - p.lo + 1
            self.assertEqual(span & (span - 1), 0)  # 2 的幂
            self.assertEqual((span.bit_length() - 1) % 2, 0)  # 偶数指数
            self.assertEqual(p.lo % span, 0)
        # 3. 段内且矩形内的每个键都必须被某个前缀覆盖
        catalog = build_catalog(segs)
        seg_intervals = merge_intervals([(s.lo, s.hi) for s in segs])
        covered_required = 0
        for lo, hi in seg_intervals:
            for key in range(lo, hi + 1):
                x, y = decode(key)
                if any(r.contains_point(x, y) for r in rects):
                    self.assertTrue(
                        any(p.lo <= key <= p.hi for p in plan.prefixes),
                        f"必中键 {key} 未被覆盖",
                    )
                    covered_required += 1
        self.assertEqual(covered_required, plan.required_keys)
        # 4. possible 按段并集统计；前缀、段区间均互不重叠，可直接相加
        possible = 0
        for p in plan.prefixes:
            for lo, hi in seg_intervals:
                possible += overlap_length(lo, hi, p.lo, p.hi)
        self.assertEqual(possible, plan.possible_keys)
        self.assertEqual(
            plan.possible_keys - plan.filtered_keys, plan.required_keys
        )
        # 5. 页费用：命中页集合费用之和，同页只收一次
        touched = set()
        for p in plan.prefixes:
            for seg in catalog.segments:
                if overlap_length(seg.lo, seg.hi, p.lo, p.hi):
                    touched.add(seg.page)
        expect_fee = sum(catalog.page_fee[pg] for pg in touched)
        self.assertEqual(expect_fee, plan.page_cost)
        self.assertEqual(tuple(sorted(touched)), plan.pages)
        # 6. 总费用 = 页费 + 前缀数 * 启动费
        self.assertEqual(
            plan.total_cost,
            plan.page_cost + len(plan.prefixes) * self.LAUNCH,
        )

    def test_grid_of_invariants(self):
        bits = 3
        cases = [
            ([Rectangle(0, 0, 8, 8)],
             [Segment(0, 63, 0, 5)]),
            ([Rectangle(1, 1, 5, 6)],
             [Segment(0, 30, 0, 4), Segment(31, 63, 1, 7)]),
            ([Rectangle(0, 0, 2, 2), Rectangle(6, 6, 8, 8)],
             [Segment(0, 5, 0, 3), Segment(50, 63, 0, 3),
              Segment(20, 25, 1, 9)]),
            # 重叠段、同页
            ([Rectangle(2, 2, 7, 7)],
             [Segment(10, 40, 0, 6), Segment(20, 50, 0, 6),
              Segment(45, 60, 2, 2)]),
        ]
        for rects, segs in cases:
            for k in (1, 2, 4, 8):
                plan = plan_rectangle_union(
                    bits, rects, segs, k, self.LAUNCH
                )
                self.assertTrue(plan.feasible)
                if plan.prefixes:
                    self._check_invariants(bits, rects, segs, plan)
                    self.assertLessEqual(len(plan.prefixes), k)

    def test_filtered_keys_match_coordinate_filter(self):
        bits = 3
        rects = [Rectangle(0, 0, 3, 3)]
        segs = [Segment(0, 63, 0, 5)]
        plan = plan_rectangle_union(bits, rects, segs, 8, 1)
        # 在“前缀覆盖 ∩ 段并集”的实际读取集合上，独立按坐标统计误扫
        catalog = build_catalog(segs)
        read_keys = set()
        for p in plan.prefixes:
            for seg in catalog.segments:
                lo = max(p.lo, seg.lo)
                hi = min(p.hi, seg.hi)
                if lo <= hi:
                    read_keys.update(range(lo, hi + 1))
        false_count = sum(
            1 for key in read_keys
            if not any(r.contains_point(*decode(key)) for r in rects)
        )
        self.assertEqual(plan.filtered_keys, false_count)
        self.assertEqual(plan.possible_keys, len(read_keys))
        self.assertEqual(
            plan.possible_keys - false_count, plan.required_keys
        )

    def test_shared_page_single_charge_end_to_end(self):
        # 三个段同页，被三个不同前缀命中，页费只收一次（取最大段费）
        segs = [
            Segment(0, 3, 0, 4),
            Segment(20, 23, 0, 9),
            Segment(40, 43, 0, 2),
        ]
        rects = [
            Rectangle(0, 0, 1, 2),
            Rectangle(0, 6, 1, 8),
        ]
        # 第三个点 (x 对应键 40..43 区域) 用一个单点矩形
        x3, y3 = decode(41)
        rects.append(Rectangle(x3, y3, x3 + 1, y3 + 1))
        plan = plan_rectangle_union(3, rects, segs, 6, 2)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.pages, (0,))
        self.assertEqual(plan.page_cost, 9)  # max(4,9,2)
        self.assertEqual(plan.total_cost, 9 + len(plan.prefixes) * 2)


if __name__ == "__main__":
    unittest.main()
