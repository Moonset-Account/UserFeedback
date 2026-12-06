"""求解器测试：手工核验的交错场景、最优性、k 阈值边界、随机差分与审计反推。"""

import os
import random
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publisher.demo import (  # noqa: E402
    CANONICAL_CANDIDATES,
    CANONICAL_EXPECTED_ACTUAL_SECTORS,
    CANONICAL_EXPECTED_CONSTRAINT_SETS,
    build_canonical_problem,
    build_demo_problem,
)
from publisher.geometry import SectorGrid, bearing_vector  # noqa: E402
from publisher.model import Floor, Landmark, Problem  # noqa: E402
from publisher.solver import (  # noqa: E402
    build_views,
    candidates_matching_broadcast,
    publish,
    solve_exhaustive,
    verify_solution,
)


def mask_to_set(mask: int) -> set[int]:
    return {i for i in range(mask.bit_length()) if (mask >> i) & 1}


class TestCanonicalGeometryMasks(unittest.TestCase):
    def setUp(self):
        self.problem = build_canonical_problem(k=5)
        self.views = {v.landmark.id: v for v in build_views(self.problem)}

    def test_actual_sectors_match_hand_computation(self):
        for lid, expected_q in CANONICAL_EXPECTED_ACTUAL_SECTORS.items():
            self.assertEqual(self.views[lid].actual_sector, expected_q, lid)

    def test_constraint_masks_match_hand_computation(self):
        for lid, expected in CANONICAL_EXPECTED_CONSTRAINT_SETS.items():
            self.assertEqual(
                mask_to_set(self.views[lid].constraint_mask), expected, lid
            )

    def test_interleaving_relations_between_masks(self):
        m1 = self.views["L1"].constraint_mask
        m2 = self.views["L2"].constraint_mask
        m3 = self.views["L3"].constraint_mask
        # L1 等值集嵌套于宽扇区 L3；L2 与 L3 交叉且 L2 是 L3 子集；
        # L1 与 L2 的交集恰为 {0,2,3}（交错约束）。
        self.assertEqual(mask_to_set(m1 | m3), mask_to_set(m3))
        self.assertEqual(mask_to_set(m2 & m3), mask_to_set(m2))
        self.assertEqual(mask_to_set(m1 & m2), {0, 2, 3})
        self.assertEqual(m1.bit_count(), 4)
        self.assertEqual(m2.bit_count(), 5)
        self.assertEqual(m3.bit_count(), 7)


class TestLiteralSpecPolicy(unittest.TestCase):
    """题面字面模型：静音允许且无静音代价，播报支付误差代价（均为正）。"""

    def test_k5_all_mute_is_unique_minimum(self):
        p = build_canonical_problem(k=5, mute_cost=0)
        sol = publish(p)
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.cost, Fraction(0))
        self.assertEqual(sol.plan.pattern, (0, 0, 0))
        self.assertEqual(sol.broadcast.sequence, (None, None, None))
        self.assertEqual(
            sol.broadcast.compact, "L1=M|L2=M|L3=M"
        )
        self.assertEqual(set(sol.auditor), set(CANONICAL_CANDIDATES))
        self.assertEqual(sol.anonymity_size, 8)
        self.assertTrue(verify_solution(p, sol))
        # 与无剪枝全枚举路径一致。
        ref = solve_exhaustive(p)
        self.assertEqual((ref.cost, ref.plan.pattern, ref.auditor_mask),
                         (sol.cost, sol.plan.pattern, sol.auditor_mask))

    def test_small_k_still_all_mute_under_free_silence(self):
        for k in (1, 2, 3):
            with self.subTest(k=k):
                sol = publish(build_canonical_problem(k=k))
                self.assertTrue(sol.feasible)
                self.assertEqual(sol.plan.pattern, (0, 0, 0))
                self.assertEqual(sol.cost, 0)
                self.assertEqual(sol.anonymity_size, 8)

    def test_k_equals_candidate_count_only_all_mute_feasible(self):
        p = build_canonical_problem(k=8)
        sol = publish(p)
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.plan.pattern, (0, 0, 0))
        self.assertEqual(sol.anonymity_size, 8)

    def test_k_exceeds_candidate_count_infeasible(self):
        p = build_canonical_problem(k=9)
        sol = publish(p)
        self.assertFalse(sol.feasible)
        self.assertIsNone(sol.plan)
        self.assertIsNone(sol.broadcast)
        self.assertEqual(sol.auditor, ())
        self.assertIn("没有任何方案", sol.note)
        self.assertFalse(verify_solution(p, sol))
        ref = solve_exhaustive(p)
        self.assertFalse(ref.feasible)


class TestGuidedTradeoffPolicy(unittest.TestCase):
    """带静音代价的策略旋钮：验证非平凡的混合最优联合方案。"""

    def setUp(self):
        self.p = build_demo_problem()  # k=5, mute costs (10,10,10)

    def test_optimal_mixed_plan_is_exactly_hand_computed(self):
        sol = publish(self.p)
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.plan.pattern, (0, 1, 1))
        self.assertEqual(sol.cost, Fraction(15))  # 10 (L1 mute) + 2 (L2) + 3 (L3)
        self.assertEqual(sol.broadcast.sequence, (None, 6, 3))
        self.assertEqual(sol.broadcast.compact, "L1=M|L2=6|L3=3")
        expected_auditor = (
            (2, 2),  # idx 0
            (1, 2),  # idx 2
            (2, 3),  # idx 3
            (2, 1),  # idx 4
            (1, 1),  # idx 6
        )
        self.assertEqual(sol.auditor, expected_auditor)
        self.assertEqual(sol.anonymity_size, 5)
        self.assertTrue(verify_solution(self.p, sol))

    def test_independent_audit_reverse_matches(self):
        sol = publish(self.p)
        reversed_set = candidates_matching_broadcast(self.p, sol.broadcast)
        self.assertEqual(tuple(reversed_set), sol.auditor)
        # 测试侧独立用公开几何 API 重算每个候选的编号串。
        views = build_views(self.p)
        id_to_view = {v.landmark.id: v for v in views}
        for ci, candidate in enumerate(self.p.candidates):
            generated = []
            for entry in sol.broadcast.entries:
                if entry.kind == "mute":
                    generated.append(None)
                else:
                    q = id_to_view[entry.landmark_id].grid.classify(
                        bearing_vector(candidate, id_to_view[entry.landmark_id].landmark.position)
                    )
                    generated.append(q)
            match = all(
                g == e.sector for g, e in zip(generated, sol.broadcast.entries)
                if e.kind == "sector"
            )
            self.assertEqual(match, (ci in mask_to_set(sol.auditor_mask)))

    def test_brute_force_table_confirms_minimum(self):
        # 独立用题目语义直接枚举 8 个方案（不调用 solver 的枚举器）。
        views = {v.landmark.id: v for v in build_views(self.p)}
        costs = {"L1": (1, 10), "L2": (2, 10), "L3": (3, 10)}  # (report, mute)
        best = None
        for bits in range(8):
            pattern = tuple((bits >> i) & 1 for i in range(3))
            mask = (1 << 8) - 1
            total = Fraction(0)
            for i, lid in enumerate(("L1", "L2", "L3")):
                if pattern[i] == 1:
                    mask &= views[lid].constraint_mask
                    total += Fraction(costs[lid][0])
                else:
                    total += Fraction(costs[lid][1])
            size = mask.bit_count()
            if size >= 5:
                key = (total, sum(pattern), pattern)
                if best is None or key < best[0]:
                    best = (key, pattern, mask)
        self.assertIsNotNone(best)
        self.assertEqual(best[1], (0, 1, 1))
        self.assertEqual(best[0][0], Fraction(15))
        self.assertEqual(mask_to_set(best[2]), {0, 2, 3, 4, 6})

    def test_publish_matches_exhaustive_oracle(self):
        self.assertEqual(
            (publish(self.p).plan.pattern, publish(self.p).cost),
            (solve_exhaustive(self.p).plan.pattern, solve_exhaustive(self.p).cost),
        )

    def test_landmark_order_changes_sequence_alignment(self):
        reversed_landmarks = tuple(reversed(self.p.landmarks))
        p_rev = Problem(
            floor=self.p.floor,
            actual=self.p.actual,
            candidates=self.p.candidates,
            k=self.p.k,
            landmarks=reversed_landmarks,
            default_mute_cost=self.p.default_mute_cost,
        )
        sol = publish(p_rev)
        # 原最优动作按新顺序为 L3 播报、L2 播报、L1 静音。
        self.assertEqual(sol.plan.pattern, (1, 1, 0))
        self.assertEqual(sol.broadcast.sequence, (3, 6, None))
        self.assertEqual(sol.cost, Fraction(15))
        self.assertEqual(set(sol.auditor), {
            (2, 2), (1, 2), (2, 3), (2, 1), (1, 1)
        })
        self.assertTrue(verify_solution(p_rev, sol))


class TestRandomDifferential(unittest.TestCase):
    """固定种子的随机合成问题：分支限界必须与全枚举预言机逐项一致。"""

    def test_150_random_instances(self):
        rng = random.Random(4880020261207)
        floor = Floor.from_cells({(x, y) for x in range(8) for y in range(8)})
        for case in range(150):
            actual = (rng.randrange(8), rng.randrange(8))
            candidates = []
            for _ in range(rng.randint(1, 10)):
                candidates.append((rng.randrange(8), rng.randrange(8)))
            if actual not in candidates:
                candidates[0] = actual
            candidates = list(dict.fromkeys(candidates))

            m = rng.randint(1, 5)
            width = rng.choice([45, 45, 45, 90, 180, 360])
            landmarks = []
            for i in range(m):
                landmarks.append(
                    Landmark(
                        id=f"R{i}",
                        name=f"路标{i}",
                        position=(rng.randrange(8), rng.randrange(8)),
                        sector_width_deg=width,
                        error_cost=rng.choice([0, 1, 2, 3, 5]),
                        mute_cost=rng.choice([None, 0, 0, 1, 2, 5, 10]),
                    )
                )
            k = rng.randint(1, len(candidates) + 1)
            p = Problem(
                floor=floor,
                actual=actual,
                candidates=candidates,
                k=k,
                landmarks=landmarks,
                default_mute_cost=rng.choice([0, 0, 1, 3]),
            )
            fast = publish(p)
            oracle = solve_exhaustive(p)
            key_fast = (
                fast.feasible,
                str(fast.cost) if fast.cost is not None else None,
                fast.plan.pattern if fast.plan else None,
                fast.auditor_mask,
            )
            key_oracle = (
                oracle.feasible,
                str(oracle.cost) if oracle.cost is not None else None,
                oracle.plan.pattern if oracle.plan else None,
                oracle.auditor_mask,
            )
            self.assertEqual(key_fast, key_oracle, msg=f"case {case} mismatch")
            if fast.feasible:
                self.assertGreaterEqual(fast.anonymity_size, k)
                self.assertTrue(verify_solution(p, fast), msg=f"case {case} verify")
                # 黑盒几何重算的候选集必须等于求解器输出。
                blackbox = candidates_matching_broadcast(p, fast.broadcast)
                self.assertEqual(tuple(blackbox), fast.auditor, msg=f"case {case} audit")
            else:
                self.assertIsNone(fast.broadcast)


class TestEdgeCases(unittest.TestCase):
    def test_actual_coincides_with_landmark_center_label(self):
        floor = Floor.from_cells({(x, y) for x in range(3) for y in range(3)})
        p = Problem(
            floor=floor,
            actual=(1, 1),
            candidates=[(1, 1), (0, 0), (2, 2)],
            k=1,
            landmarks=[Landmark(id="C", position=(1, 1), sector_width_deg=45, error_cost=1)],
        )
        view = build_views(p)[0]
        self.assertEqual(view.actual_sector, -1)  # CENTER_SECTOR
        self.assertEqual(mask_to_set(view.constraint_mask), {0})
        sol = publish(p)  # 字面免费静音 -> 全静音最优，仍可正常产出
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.plan.pattern, (0,))
        # 强制播报中心标签时，审核集只剩同格候选。
        sol_report = solve_exhaustive(p)  # 最优仍是静音；直接检查视图掩码语义
        self.assertEqual(view.label_masks[-1], 1 << 0)

    def test_actual_not_among_candidates_still_solved(self):
        floor = Floor.from_cells({(x, y) for x in range(5) for y in range(5)})
        p = Problem(
            floor=floor,
            actual=(0, 0),  # 在楼层内但不在候选集
            candidates=[(4, 0), (0, 4), (4, 4), (1, 0)],
            k=1,
            landmarks=[Landmark(id="E", position=(4, 0), sector_width_deg=45, error_cost=2)],
        )
        sol = publish(p)
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.cost, 0)  # 免费全静音
        # 几何上 actual(0,0)->L(4,0) 为正东扇区 0；候选 (1,0) 也在该扇区。
        view = build_views(p)[0]
        self.assertEqual(view.actual_sector, 0)
        self.assertIn(3, mask_to_set(view.constraint_mask))  # 候选 (1,0) 下标 3

    def test_repeated_publish_is_deterministic(self):
        p = build_demo_problem()
        first = publish(p)
        for _ in range(5):
            again = publish(p)
            self.assertEqual(again.plan.pattern, first.plan.pattern)
            self.assertEqual(again.cost, first.cost)
            self.assertEqual(again.auditor_mask, first.auditor_mask)

    def test_single_landmark_threshold_boundaries(self):
        floor = Floor.from_cells([(x, 0) for x in range(5)])
        # 候选均不在路标格心 (4,0) 上；与路标同在水平线，方位全为正东 S0。
        candidates = [(1, 0), (0, 0), (2, 0), (3, 0)]
        p = Problem(
            floor=floor,
            actual=(1, 0),
            candidates=candidates,
            k=3,
            landmarks=[Landmark(id="L", position=(4, 0), sector_width_deg=45, error_cost=1)],
        )
        # 所有候选方位均为正东 S0，播报约束不筛人。
        view = build_views(p)[0]
        self.assertEqual(view.constraint_mask, (1 << 4) - 1)
        sol = publish(p)
        self.assertEqual(sol.plan.pattern, (0,))  # 免费静音最优
        # 给播报/静音设置代价使播报成为首选，且约束仍满足 k。
        p2 = Problem(
            floor=p.floor, actual=p.actual, candidates=p.candidates, k=3,
            landmarks=[Landmark(id="L", position=(4, 0), error_cost=1, mute_cost=9)],
        )
        sol2 = publish(p2)
        self.assertEqual(sol2.plan.pattern, (1,))
        self.assertEqual(sol2.cost, Fraction(1))
        self.assertEqual(sol2.anonymity_size, 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
