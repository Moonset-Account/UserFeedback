"""端到端本地合成数据战役：正常分布、边界容差、重试交错、随机有理分布。

所有数据均为测试内合成的整数计数 / 有理分数；仿真使用固定种子的
标准库随机位源，全程离线。
"""

import random
import unittest
from fractions import Fraction

from noise_table import (
    InfeasibleSpecError,
    accept_plan,
    build_plan,
    exact_optimize,
    heuristic_optimize,
    make_spec,
    tree_from_dict,
    tree_to_dict,
    verify_tree,
)


# 手工设计的确定性场景：(描述, 构造参数, 期望可行, 期望最优成本或 None)
HAND_CASES = [
    {
        "name": "dyadic-half",
        "kwargs": dict(counts=[1, 1], max_depth=1, tolerances="0"),
        "exact": True, "expected_cost": Fraction(1),
    },
    {
        "name": "thirds-retry",
        "kwargs": dict(targets=[Fraction(1, 3), Fraction(2, 3)],
                        max_depth=2, tolerances="0"),
        "exact": True, "expected_cost": Fraction(2),
    },
    {
        "name": "rare-seventh",
        "kwargs": dict(counts=[1, 6], max_depth=3, tolerances="0"),
        "exact": True, "expected_cost": Fraction(2),
    },
    {
        "name": "uniform-three",
        "kwargs": dict(counts=[1, 1, 1], max_depth=2, tolerances="0"),
        "exact": True, "expected_cost": Fraction(8, 3),
    },
    {
        "name": "decimal-tolerance-boundary",
        "kwargs": dict(counts=[3, 7], max_depth=4, tolerances="0.0125"),
        "exact": True, "expected_cost": None,
    },
    {
        "name": "mixed-tolerances",
        "kwargs": dict(counts=[1, 2, 3], max_depth=4,
                       tolerances=[Fraction(0), Fraction(1, 100), Fraction(1, 100)]),
        "exact": True, "expected_cost": None,
    },
]


class TestHandCraftedCampaign(unittest.TestCase):
    def test_each_hand_case_builds_accepts_and_roundtrips(self):
        for case in HAND_CASES:
            with self.subTest(case=case["name"]):
                spec = make_spec(name=case["name"], **case["kwargs"])
                plan = build_plan(spec)  # auto：小深度走精确 DP
                self.assertTrue(plan.optimal, f"{case['name']} 小深度应走精确 DP")
                if case["expected_cost"] is not None:
                    self.assertEqual(plan.cost, case["expected_cost"])
                report = plan.verify(simulate=True, samples=20000, seed=1000 + len(case["name"]))
                self.assertTrue(report.accepted, msg=report.summary())

                # 序列化 -> 反序列化 -> 独立验收
                restored = tree_from_dict(tree_to_dict(plan.tree))
                self.assertTrue(verify_tree(restored, spec).accepted)
                payload = plan.to_dict()
                self.assertIn("cost", payload)
                self.assertIsInstance(payload["cost"], str)  # 分数序列化为字符串

    def test_explicit_exact_and_greedy_on_small_cases(self):
        rare = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        exact_plan = build_plan(rare, method="exact")
        greedy_result = heuristic_optimize(rare)
        self.assertTrue(greedy_result.feasible)
        self.assertEqual(greedy_result.plan.cost, exact_plan.cost)  # 贪心也找到最优结构

        uniform3 = make_spec(counts=[1, 1, 1], max_depth=6, tolerances="0")
        greedy_u3 = heuristic_optimize(uniform3).plan
        self.assertEqual(greedy_u3.cost, Fraction(8, 3))  # 与 L=2 精确最优同成本

    def test_auto_routes_large_depth_to_heuristic_but_still_accepts(self):
        spec = make_spec(counts=[10, 20, 30, 40], max_depth=10, tolerances="0.02")
        plan = build_plan(spec)  # auto 估算工作量超预算 -> greedy
        self.assertFalse(plan.optimal)
        self.assertTrue(plan.method.startswith("greedy"))
        report = accept_plan(plan)
        self.assertTrue(report.accepted, report.issues)
        self.assertGreater(plan.cost, Fraction(0))

    def test_positional_spec_and_keyword_entrypoints(self):
        spec = make_spec(counts=[1, 1], max_depth=1, tolerances="0")
        p1 = build_plan(spec)
        p2 = build_plan(targets=["1/2", "1/2"], max_depth=1, tolerances="0")
        self.assertEqual(p1.cost, p2.cost)
        from noise_table import construct
        p3 = construct(counts=[1, 6], max_depth=3, tolerances="0")
        self.assertEqual(p3.cost, Fraction(2))


class TestSeededRandomCampaign(unittest.TestCase):
    def test_random_rational_distributions_all_accepted_with_simulation(self):
        rng = random.Random(20261208)
        seeds = 0
        for trial in range(14):
            k = rng.randint(2, 5)
            counts = [rng.randint(1, 12) for _ in range(k)]
            depth = rng.randint(5, 7)
            eps = Fraction(1, rng.choice([20, 25, 50]))  # 宽松但非平凡
            spec = make_spec(counts=counts, max_depth=depth, tolerances=eps,
                             name=f"random-{trial}")
            with self.subTest(trial=trial, counts=counts, depth=depth, eps=str(eps)):
                plan = build_plan(spec)
                self.assertIsNotNone(plan.tree)
                # 精确约束（验收模块独立遍历复算）
                report = accept_plan(plan)
                self.assertTrue(report.accepted, msg=report.summary())
                for cat in report.categories:
                    self.assertLessEqual(cat.absolute_error, cat.tolerance)
                # 合成仿真核对实现（固定种子）
                sim_report = plan.verify(simulate=True, samples=12000, seed=5000 + seeds)
                self.assertTrue(sim_report.accepted,
                                msg=f"sim failed: {sim_report.simulation_checks}")
                seeds += 1

    def test_random_tight_small_depth_either_exact_or_clear_infeasible(self):
        # 紧误差 + 小深度：库必须给出可行计划或明确的 InfeasibleSpecError，
        # 绝不能返回未通过验收的树。
        rng = random.Random(424242)
        for trial in range(8):
            k = rng.randint(2, 4)
            counts = [rng.randint(1, 9) for _ in range(k)]
            depth = rng.randint(2, 4)
            spec = make_spec(counts=counts, max_depth=depth,
                             tolerances=Fraction(1, 1000))
            try:
                plan = build_plan(spec, method="auto")
            except InfeasibleSpecError:
                result = exact_optimize(spec, cross_check=False)
                self.assertFalse(result.feasible)
                continue
            report = accept_plan(plan)
            self.assertTrue(report.accepted, msg=report.summary())


if __name__ == "__main__":
    unittest.main()
