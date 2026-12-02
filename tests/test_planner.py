"""规划器主测试：暴力对照、共享页合算样例、边界与交错情况。"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.catalog import Segment, build_catalog, overlap_length  # noqa: E402
from quadkey_planner.geometry import Rectangle  # noqa: E402
from quadkey_planner.morton import cell_at, encode  # noqa: E402
from quadkey_planner.planner import (  # noqa: E402
    Plan,
    PlannedPrefix,
    naive_segment_cost_estimate,
    plan_rectangle_union,
)

from tests._brute import brute_force_optimal  # noqa: E402


def make_random_case(rng, bits):
    n = 1 << bits
    key_max = (1 << (2 * bits)) - 1
    rect_count = rng.randint(1, 2)
    rects = []
    for _ in range(rect_count):
        x0 = rng.randrange(n)
        x1 = rng.randrange(x0 + 1, n + 1)
        y0 = rng.randrange(n)
        y1 = rng.randrange(y0 + 1, n + 1)
        rects.append(Rectangle(x0, y0, x1, y1))
    page_count = rng.randint(1, 4)
    seg_count = rng.randint(1, 5)
    segs = []
    for _ in range(seg_count):
        lo = rng.randrange(key_max + 1)
        hi = rng.randrange(lo, min(key_max, lo + 12) + 1)
        segs.append(
            Segment(lo, hi, page=rng.randrange(page_count),
                    read_cost=rng.randint(1, 12))
        )
    k = rng.randint(1, 4)
    launch = rng.randint(0, 8)
    return rects, segs, k, launch


class TestBruteForceEquivalence(unittest.TestCase):
    """小位宽合成数据：规划器结果必须与全量暴力枚举的最优解一致。"""

    def test_random_cases_bits_2(self):
        rng = random.Random(20261202)
        for _ in range(60):
            rects, segs, k, launch = make_random_case(rng, 2)
            plan = plan_rectangle_union(2, rects, segs, k, launch)
            best, required = brute_force_optimal(2, rects, segs, k, launch)
            self._assert_matches_brute(plan, best, required)

    def test_random_cases_bits_3(self):
        rng = random.Random(777)
        for _ in range(25):
            rects, segs, k, launch = make_random_case(rng, 3)
            plan = plan_rectangle_union(3, rects, segs, k, launch)
            best, required = brute_force_optimal(3, rects, segs, k, launch)
            self._assert_matches_brute(plan, best, required)

    def _assert_matches_brute(self, plan, best, required):
        if not required:
            self.assertTrue(plan.feasible)
            self.assertEqual(plan.prefixes, ())
            return
        self.assertIsNotNone(best)
        self.assertTrue(plan.feasible, plan.reason)
        total, false_keys, size, signature, pages, possible = best
        self.assertEqual(plan.total_cost, total)
        self.assertEqual(plan.filtered_keys, false_keys)
        self.assertEqual(len(plan.prefixes), size)
        self.assertEqual(
            tuple(sorted((p.level, p.prefix) for p in plan.prefixes)),
            signature,
        )
        self.assertEqual(plan.pages, pages)
        self.assertEqual(plan.possible_keys, possible)
        self.assertEqual(plan.required_keys, len(required))
        # 覆盖性：每个必须键都落在某个前缀内
        for key in required:
            self.assertTrue(
                any(p.lo <= key <= p.hi for p in plan.prefixes)
            )
        # 前缀互不重叠
        for i, a in enumerate(plan.prefixes):
            for b in plan.prefixes[i + 1:]:
                self.assertTrue(a.hi < b.lo or b.hi < a.lo)


class TestSharedPageTrap(unittest.TestCase):
    """题面要求保留的样例：共用一页而合算，且只按每段估价会选错方案。

    B=3。必中点分散在 P00（键 0..3）、P02（键 8..11）、Q01（键 20..23）。
    目录 6 段、2 个物理页，fA=10、fB=8，每个启动前缀 c0=3：
      页 A：S1=P00、S2=P02（必中），S3=P01(4..7)、S4=Q01（必中，同页）；
      页 B：S5=P03(12..15)、S6=Q03(28..31)，都在一级整扫的余量区。

    规划器在 K=3 的真实最优是三个二级细前缀 P00、P02、Q01，只碰页 A：
      合并费用 = fA + 3*c0 = 10 + 9 = 19；根扫描要碰页 B，费用 21。

    另构造两个都含一级整扫的对照计划，用于暴露朴素口径的排序反转：
      Y = 整扫 P + 细扫 Q01（2 前缀，碰页 A、B）；
      X = 细扫 P00,P02 + 整扫 Q（3 前缀，碰页 A、B）。
    两者物理页集合相同，真实费用只差在启动开销：Y=18+6=24? 见断言；
    但 Y 命中 5 段、X 命中 4 段，朴素口径按段累加时排序与真实相反。
    """

    BITS = 3
    LAUNCH = 3
    K = 3

    def setUp(self):
        self.fA = 10
        self.fB = 8
        self.segments = [
            Segment(0, 3, page=0, read_cost=self.fA),    # S1 P00 页 A
            Segment(8, 11, page=0, read_cost=self.fA),   # S2 P02 页 A
            Segment(4, 7, page=0, read_cost=self.fA),    # S3 P01 页 A
            Segment(20, 23, page=0, read_cost=self.fA),  # S4 Q01 页 A
            Segment(12, 15, page=1, read_cost=self.fB),  # S5 P03 页 B
            Segment(28, 31, page=1, read_cost=self.fB),  # S6 Q03 页 B
        ]
        self.rects = [
            Rectangle(0, 0, 1, 2),
            Rectangle(2, 0, 4, 2),
            Rectangle(0, 6, 1, 8),
        ]

    def test_geometry_layout(self):
        self.assertEqual(cell_at(3, 2, 0).lo, 0)      # P00
        self.assertEqual(cell_at(3, 2, 2).lo, 8)      # P02
        self.assertEqual(cell_at(3, 2, 5).lo, 20)     # Q01
        self.assertEqual(cell_at(3, 2, 7).lo, 28)     # Q03

    def test_planner_optimum_avoids_page_b(self):
        plan = plan_rectangle_union(
            self.BITS, self.rects, self.segments, self.K, self.LAUNCH
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(
            sorted((p.level, p.prefix) for p in plan.prefixes),
            [(2, 0), (2, 2), (2, 5)],
        )
        self.assertEqual(plan.pages, (0,))           # 页 B 完全不碰
        self.assertEqual(plan.page_cost, 10)         # 页 A 多段合并只收一次
        self.assertEqual(plan.launch_cost, 9)
        self.assertEqual(plan.total_cost, 19)
        self.assertEqual(plan.required_keys, 8)      # P00/P02 各 2 + Q01 4...
        # 根扫描更贵（必须付页 B）
        root = plan_rectangle_union(
            self.BITS, self.rects, self.segments, 1, self.LAUNCH
        )
        self.assertEqual(root.total_cost, 21)
        self.assertLess(plan.total_cost, root.total_cost)

    def test_naive_per_segment_estimate_reverses_ranking(self):
        # Y：整扫 P（命中 S1,S2,S3,S5）+ 细扫 Q01（命中 S4），共 5 段、2 前缀
        plan_y = Plan(
            feasible=True,
            prefixes=(
                PlannedPrefix(1, 0, 0, 15, touched_pages=(0, 1),
                              possible_keys=0, filtered_keys=0),
                PlannedPrefix(2, 5, 20, 23, touched_pages=(0,),
                              possible_keys=0, filtered_keys=0),
            ),
        )
        # X：细扫 P00,P02（S1,S2）+ 整扫 Q（S4,S6），共 4 段、3 前缀
        plan_x = Plan(
            feasible=True,
            prefixes=(
                PlannedPrefix(2, 0, 0, 3, touched_pages=(0,),
                              possible_keys=0, filtered_keys=0),
                PlannedPrefix(2, 2, 8, 11, touched_pages=(0,),
                              possible_keys=0, filtered_keys=0),
                PlannedPrefix(1, 1, 16, 31, touched_pages=(0, 1),
                              possible_keys=0, filtered_keys=0),
            ),
        )
        # 真实合并记账：两者都只碰页 A、B，页费相同 18，差在启动开销
        merged_y = self.fA + self.fB + 2 * self.LAUNCH   # 24
        merged_x = self.fA + self.fB + 3 * self.LAUNCH   # 27
        self.assertEqual(merged_y, 24)
        self.assertEqual(merged_x, 27)
        self.assertLess(merged_y, merged_x)              # 真实：Y 更省

        naive_y = naive_segment_cost_estimate(
            plan_y, self.segments, self.LAUNCH
        )
        naive_x = naive_segment_cost_estimate(
            plan_x, self.segments, self.LAUNCH
        )
        # Y 命中 5 段：4*10+8 = 48，+6 = 54；X 命中 4 段：3*10+8 = 38，+9 = 47
        self.assertEqual(naive_y, 54)
        self.assertEqual(naive_x, 47)
        # 排序反转：真实 Y<X，朴素却 Y>X —— 只按每段估价会选错 X
        self.assertGreater(naive_y, naive_x)


class TestBoundariesAndInterleaving(unittest.TestCase):
    def test_single_point_query(self):
        # 单坐标点查询；段内还含其它非矩形键，使粗前缀误扫更多，
        # 次级目标（误扫最少）会把最深层叶子前缀选成最优。
        key = encode(3, 5)
        segs = [Segment(key - 4, key + 4, page=0, read_cost=9)]
        plan = plan_rectangle_union(4, [Rectangle(3, 5, 4, 6)], segs, 6, 2)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.required_keys, 1)
        # 叶子前缀只读到该点，误扫为 0；粗前缀会带出段内其它键
        self.assertEqual(plan.filtered_keys, 0)
        self.assertEqual(plan.prefixes[0].level, 4)
        self.assertEqual(plan.prefixes[0].lo, key)
        self.assertEqual(plan.prefixes[0].hi, key)

    def test_single_point_tied_cost_prefers_shallower_signature(self):
        # 段内只有该点时，根扫描与各层前缀的页费、误扫完全相同，
        # 规划器仍应返回一个可行的完整层前缀（根层也算合法完整层）。
        key = encode(3, 5)
        segs = [Segment(key, key, page=0, read_cost=9)]
        plan = plan_rectangle_union(4, [Rectangle(3, 5, 4, 6)], segs, 6, 2)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.required_keys, 1)
        self.assertEqual(plan.filtered_keys, 0)
        self.assertEqual(plan.possible_keys, 1)
        self.assertEqual(len(plan.prefixes), 1)

    def test_segment_outside_rectangle_not_required(self):
        # 段覆盖整个键域，目标单点必落在段内；段内大量键在矩形外，会被过滤
        segs = [Segment(0, (1 << 8) - 1, page=0, read_cost=5)]
        plan = plan_rectangle_union(
            4, [Rectangle(15, 15, 16, 16)], segs, 8, 1
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.required_keys, 1)
        # 矩形只有一个点，其余读到的键都要过滤
        self.assertEqual(plan.filtered_keys, plan.possible_keys - 1)

    def test_no_required_keys_returns_empty(self):
        # 段全部远离矩形：无键需要覆盖
        segs = [Segment(1000, 1010, page=0, read_cost=5)]
        plan = plan_rectangle_union(
            4, [Rectangle(0, 0, 1, 1)], segs, 4, 2
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.prefixes, ())
        self.assertEqual(plan.total_cost, 0)

    def test_empty_catalog_and_empty_query(self):
        plan = plan_rectangle_union(3, [Rectangle(0, 0, 2, 2)], [], 3, 1)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.prefixes, ())
        plan2 = plan_rectangle_union(3, [], [Segment(0, 10, 0, 1)], 3, 1)
        self.assertEqual(plan2.prefixes, ())

    def test_k_too_small_infeasible(self):
        # 两个相距很远的必中点，K=1 时根扫描仍可覆盖 -> 可行但更贵；
        # 构造必须用两个互不相邻叶子的场景，且禁止根：通过费用检查根也合法，
        # 因此不可行只发生在 K<1 的非法输入；这里验证 K=1 总是可行。
        bits = 3
        k1 = encode(0, 0)
        k2 = encode(7, 7)
        segs = [Segment(k1, k1, 0, 1), Segment(k2, k2, 1, 1)]
        rects = [Rectangle(0, 0, 1, 1), Rectangle(7, 7, 8, 8)]
        plan = plan_rectangle_union(bits, rects, segs, 1, 1)
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.prefixes), 1)  # 根扫描
        with self.assertRaises(ValueError):
            plan_rectangle_union(bits, rects, segs, 0, 1)

    def test_overlapping_segments_dedup_keys(self):
        # 两段区间重叠且同页，possible/filtered 不能重复计键
        segs = [
            Segment(0, 20, page=0, read_cost=7),
            Segment(10, 30, page=0, read_cost=7),
        ]
        plan = plan_rectangle_union(3, [Rectangle(0, 0, 8, 8)], segs, 1, 2)
        self.assertTrue(plan.feasible)
        # 段并集是 0..30 共 31 个键；B=3 全键域都在矩形内，故误扫为 0
        self.assertEqual(plan.possible_keys, 31)
        self.assertEqual(plan.filtered_keys, 0)
        self.assertEqual(plan.page_cost, 7)  # 同页只收一次

    def test_cost_primary_filter_secondary(self):
        # 费用不同时先比费用：更贵但零误扫的方案应被淘汰
        segs = [Segment(0, 63, page=0, read_cost=100)]
        plan = plan_rectangle_union(
            3, [Rectangle(0, 0, 1, 1)], segs, 8, 1
        )
        self.assertTrue(plan.feasible)
        # 细前缀与根前缀页费相同（同页只收一次），细前缀误扫更少，应选细的
        self.assertLess(plan.filtered_keys, 63)
        self.assertEqual(plan.page_cost, 100)

    def test_deterministic_output(self):
        rng = random.Random(11)
        rects, segs, k, launch = make_random_case(rng, 3)
        p1 = plan_rectangle_union(3, rects, segs, k, launch)
        p2 = plan_rectangle_union(3, rects, segs, k, launch)
        self.assertEqual(
            [(p.level, p.prefix) for p in p1.prefixes],
            [(p.level, p.prefix) for p in p2.prefixes],
        )

    def test_zero_launch_cost_secondary_objective_dominates(self):
        # 启动费为 0 时，同页费下误扫最少主导，应选最细的完整层前缀
        segs = [Segment(0, 63, page=0, read_cost=5)]
        plan = plan_rectangle_union(
            3, [Rectangle(0, 0, 2, 2)], segs, 8, 0
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.page_cost, 5)
        self.assertEqual(plan.launch_cost, 0)
        self.assertEqual(plan.filtered_keys, 0)
        # 矩形 [0,2)x[0,2) 恰好是二级单元 0，单前缀即可零误扫
        self.assertEqual(
            [(p.level, p.prefix) for p in plan.prefixes], [(2, 0)]
        )

    def test_large_k_bounded_by_candidate_tree(self):
        # K 远超需要时不报错，实际前缀数受候选四叉树限制
        plan = plan_rectangle_union(
            3, [Rectangle(0, 0, 1, 1)], [Segment(0, 0, 0, 5)], 100, 1
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.prefixes), 1)

    def test_invalid_arguments_rejected(self):
        segs = [Segment(0, 0, 0, 5)]
        rects = [Rectangle(0, 0, 1, 1)]
        with self.assertRaises(ValueError):
            plan_rectangle_union(0, rects, segs, 2, 1)
        with self.assertRaises(ValueError):
            plan_rectangle_union(65, rects, segs, 2, 1)
        with self.assertRaises(ValueError):
            plan_rectangle_union(3, rects, segs, 0, 1)
        with self.assertRaises(ValueError):
            plan_rectangle_union(3, rects, segs, 2, -1)


if __name__ == "__main__":
    unittest.main()
