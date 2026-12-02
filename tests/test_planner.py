"""规划器：预算约束、最少重复读取择优、DP 对穷举一致性、并集账目。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest
from itertools import combinations

from tileconv import Rect, analyze_chain
from tileconv.errors import PlanningError
from tileconv.planner import (
    Plan,
    evaluate_strip,
    plan_strips,
    plan_strips_greedy,
    union_area,
)

from tests._helpers import make_chain


def partitions(n):
    for cuts in range(n):
        for combo in combinations(range(1, n), cuts):
            bounds = (0,) + combo + (n,)
            yield tuple(bounds[i + 1] - bounds[i] for i in range(len(bounds) - 1))


def brute_force_best(chain, budget):
    """穷举全部整数切分，复刻规划器的择优键，返回最优高度序列。"""
    analyses = analyze_chain(chain)
    out_rows = analyses[-1].output_rows
    out_cols = analyses[-1].output_cols
    candidates = []
    for heights in partitions(out_rows):
        strips = []
        start = 0
        for height in heights:
            rect = Rect(start, 0, start + height, out_cols)
            strips.append(evaluate_strip(analyses, chain, len(strips), rect))
            start += height
        peak = max(s.peak_pair_cells for s in strips)
        if peak > budget:
            continue
        image_total = sum(s.image_read_cells for s in strips)
        candidates.append((image_total, len(heights), heights))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


class TestUnionArea(unittest.TestCase):
    def test_disjoint_and_overlap(self):
        self.assertEqual(union_area([Rect(0, 0, 2, 2), Rect(0, 2, 2, 4)]), 8)
        # 两个 3x3 正方形在 2x2 角区重叠：9 + 9 - 4 = 14
        self.assertEqual(union_area([Rect(0, 0, 3, 3), Rect(1, 1, 4, 4)]), 14)
        self.assertEqual(union_area([]), 0)

    def test_stacked_overlap_rows(self):
        rects = [Rect(0, 0, 2, 4), Rect(1, 0, 3, 4)]
        self.assertEqual(union_area(rects), 12)  # 3 行 × 4 列


class TestPlanner(unittest.TestCase):
    def test_invalid_budget(self):
        chain = make_chain(1)
        with self.assertRaises(PlanningError):
            plan_strips(chain, 0)

    def test_infeasible_when_budget_too_small(self):
        chain = make_chain(2)
        analyses = analyze_chain(chain)
        # 单行条带的最小峰值都高于该预算。
        min_peak = min(
            evaluate_strip(
                analyses, chain, 0, Rect(r, 0, r + 1, analyses[-1].output_cols)
            ).peak_pair_cells
            for r in range(analyses[-1].output_rows)
        )
        with self.assertRaises(PlanningError):
            plan_strips(chain, min_peak - 1)

    def test_plan_covers_full_output_and_respects_budget(self):
        chain = make_chain(3)
        analyses = analyze_chain(chain)
        out_rows, out_cols = analyses[-1].output_rows, analyses[-1].output_cols
        plan = plan_strips(chain, 10**6)
        self.assertIsInstance(plan, Plan)
        # 条带首尾相接、无重叠且铺满输出行。
        self.assertEqual(plan.strips[0].output_rect.top, 0)
        self.assertEqual(plan.strips[-1].output_rect.bottom, out_rows)
        for prev, nxt in zip(plan.strips, plan.strips[1:]):
            self.assertEqual(prev.output_rect.bottom, nxt.output_rect.top)
        for strip in plan.strips:
            self.assertEqual(strip.output_rect.left, 0)
            self.assertEqual(strip.output_rect.right, out_cols)
            self.assertLessEqual(strip.peak_pair_cells, 10**6)

    def test_large_budget_prefers_single_strip_zero_repeat(self):
        chain = make_chain(4)
        plan = plan_strips(chain, 10**9)
        self.assertEqual(len(plan.strips), 1)
        self.assertEqual(plan.repeated_image_reads, 0)
        # 并集等于原图读取面积之和（单条带无重复）。
        self.assertEqual(plan.image_read_union, plan.image_read_total)

    def test_repeated_reads_accounting_identity(self):
        chain = make_chain(5)
        plan = plan_strips(chain, _moderate_budget(chain))
        self.assertEqual(
            plan.repeated_image_reads,
            plan.image_read_total - plan.image_read_union,
        )
        self.assertGreaterEqual(plan.repeated_image_reads, 0)

    def test_dp_matches_brute_force_across_budgets(self):
        for seed in range(12):
            chain = make_chain(100 + seed)
            analyses = analyze_chain(chain)
            peaks = set()
            for heights in partitions(analyses[-1].output_rows):
                strips, start = [], 0
                for height in heights:
                    rect = Rect(start, 0, start + height,
                                analyses[-1].output_cols)
                    strips.append(evaluate_strip(analyses, chain, len(strips), rect))
                    start += height
                peaks.add(max(s.peak_pair_cells for s in strips))
            for budget in sorted(peaks):
                expected = brute_force_best(chain, budget)
                plan = plan_strips(chain, budget)
                self.assertEqual(
                    plan.strip_heights, expected,
                    msg=f"seed={seed} budget={budget}",
                )

    def test_greedy_never_cheaper_than_optimal(self):
        # 贪心可行时，其重复读取不可能少于最优解（只可能相等或更差）。
        for seed in range(8):
            chain = make_chain(300 + seed)
            budget = _moderate_budget(chain)
            optimal = plan_strips(chain, budget)
            greedy = plan_strips_greedy(chain, budget)
            self.assertGreaterEqual(
                greedy.image_read_total, optimal.image_read_total
            )
            for strip in greedy.strips:
                self.assertLessEqual(strip.peak_pair_cells, budget)


def _moderate_budget(chain):
    analyses = analyze_chain(chain)
    out_cols = analyses[-1].output_cols
    single_row_peaks = [
        evaluate_strip(analyses, chain, 0, Rect(r, 0, r + 1, out_cols)).peak_pair_cells
        for r in range(analyses[-1].output_rows)
    ]
    # 取一个保证可行但偏紧的预算：单行峰值最大值。
    return max(single_row_peaks)


if __name__ == "__main__":
    unittest.main()
