"""精确 DP 最优成本、独立暴力交叉校验、重试必要性与单调性测试。"""

import dataclasses
import json
import unittest
from fractions import Fraction

from noise_table import (
    InfeasibleSpecError,
    Plan,
    Spec,
    analyze_retry_requirement,
    brute_force_optimal,
    build_plan,
    exact_optimize,
    exact_rare_probability,
    make_spec,
    optimal_cost,
    verify_tree,
)
from noise_table.optimize import estimate_exact_work


class TestCanonicalCases(unittest.TestCase):
    def test_dyadic_half_half_depth1_cost_one(self):
        spec = make_spec(counts=[1, 1], max_depth=1, tolerances="0")
        result = exact_optimize(spec)
        self.assertTrue(result.feasible)
        plan = result.plan
        self.assertIsNotNone(plan)
        self.assertTrue(plan.optimal)
        self.assertEqual(plan.cost, Fraction(1))
        self.assertEqual(plan.probabilities, (Fraction(1, 2), Fraction(1, 2)))
        self.assertFalse(plan.uses_retry)
        # 证书记录了可复算的搜索规模
        cert = plan.certificate
        self.assertEqual(cert["dp_profile_sizes"], {0: 3, 1: 6})
        self.assertEqual(cert["dp_pair_combinations"], 9)  # dp0 有 3 个状态，3^2
        self.assertEqual(cert["brute_force_cross_check"]["match"], True)
        report = verify_tree(plan.tree, spec)
        self.assertTrue(report.accepted, report.issues)

    def test_one_third_two_thirds_depth2_exact_via_retry(self):
        spec = make_spec(targets=[Fraction(1, 3), Fraction(2, 3)],
                         max_depth=2, tolerances="0")
        result = exact_optimize(spec)
        plan = result.plan
        self.assertEqual(plan.cost, Fraction(2))
        self.assertEqual(plan.probabilities, (Fraction(1, 3), Fraction(2, 3)))
        self.assertTrue(plan.uses_retry)
        self.assertEqual((plan.counts, plan.retry_units, plan.N, plan.K),
                         ((1, 2), 1, 3, 6))
        self.assertEqual(plan.certificate["brute_force_cross_check"]["match"], True)
        self.assertTrue(plan.verify().accepted)

    def test_rare_seventh_requires_retry_and_returns_exact_probability(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0", name="rare")
        analysis = analyze_retry_requirement(spec)
        self.assertTrue(analysis.retry_required_for_feasibility)
        self.assertTrue(analysis.with_retry.feasible)
        self.assertFalse(analysis.without_retry.feasible)

        plan = analysis.with_retry.plan
        self.assertEqual(plan.cost, Fraction(2))
        # 稀有结果的确切概率必须是精确分数，而不是浮点近似
        self.assertEqual(plan.exact_probability(0), Fraction(1, 7))
        self.assertEqual(plan.exact_probability(1), Fraction(6, 7))
        self.assertEqual(exact_rare_probability(spec, 0), Fraction(1, 7))

        # 无重试对照：dyadic 网格 1/8 与 1/7 的误差 1/56 > 0，精确约束无解
        nr = exact_optimize(make_spec(counts=[1, 6], max_depth=3,
                                      tolerances="0", allow_retry=False))
        self.assertFalse(nr.feasible)
        self.assertIsNone(nr.plan)
        self.assertIn("no count vector", nr.certificate["diagnostics"]["reason"])

        # 分析结果可 JSON 序列化（分数转字符串）
        payload = json.dumps(analysis.to_dict(), ensure_ascii=False)
        self.assertIn("1/7", payload)
        self.assertTrue(plan.verify().accepted)

    def test_uniform_three_depth2_cost_eight_thirds(self):
        spec = make_spec(counts=[1, 1, 1], max_depth=2, tolerances="0")
        result = exact_optimize(spec)
        plan = result.plan
        self.assertEqual(plan.cost, Fraction(8, 3))
        self.assertEqual(plan.probabilities,
                         (Fraction(1, 3), Fraction(1, 3), Fraction(1, 3)))
        self.assertTrue(plan.uses_retry)  # 4 个等权叶子中 1 个是重试
        self.assertEqual(plan.certificate["brute_force_cross_check"]["match"], True)

    def test_deterministic_single_category_depth0_cost_zero(self):
        spec = Spec(targets=(Fraction(1),), tolerances=(Fraction(0),), max_depth=0)
        result = exact_optimize(spec)
        plan = result.plan
        self.assertEqual(plan.cost, Fraction(0))
        self.assertEqual(plan.probabilities, (Fraction(1),))
        self.assertFalse(plan.uses_retry)
        report = plan.verify()
        self.assertTrue(report.accepted, report.issues)

    def test_deterministic_single_category_deep_cap_cost_zero(self):
        spec = make_spec(counts=[5], max_depth=4, tolerances="0")
        plan = build_plan(spec, method="exact")
        self.assertEqual(plan.cost, Fraction(0))
        # 根即类别叶，无需取位
        from noise_table import Leaf
        self.assertIsInstance(plan.tree, Leaf)
        self.assertEqual(plan.tree.index, 0)


class TestToleranceBoundaries(unittest.TestCase):
    def test_inclusive_error_boundary(self):
        # L=1 的 dyadic 网格给出 (1/2,1/2)，与 (1/3,2/3) 的误差恰为 1/6
        eps = Fraction(1, 6)
        spec_ok = make_spec(targets=[Fraction(1, 3), Fraction(2, 3)],
                            max_depth=1, tolerances=eps)
        plan = build_plan(spec_ok, method="exact")
        self.assertEqual(plan.cost, Fraction(1))
        report = verify_tree(plan.tree, spec_ok)
        self.assertTrue(report.accepted)
        cat0 = report.categories[0]
        self.assertEqual(cat0.absolute_error, eps)
        self.assertTrue(cat0.within_tolerance)  # 闭区间，等号允许

    def test_just_below_boundary_infeasible(self):
        eps = Fraction(1, 6) - Fraction(1, 10**6)
        spec = make_spec(targets=[Fraction(1, 3), Fraction(2, 3)],
                         max_depth=1, tolerances=eps)
        result = exact_optimize(spec, cross_check=False)
        self.assertFalse(result.feasible)
        with self.assertRaises(InfeasibleSpecError):
            build_plan(spec, method="exact")


class TestOptimalityCrossCheck(unittest.TestCase):
    """DP 与独立暴力枚举在多组合成有理分布上成本必须一致。"""

    CASES = [
        dict(targets=[Fraction(1, 3), Fraction(2, 3)], max_depth=2, tol="0"),
        dict(counts=[1, 6], max_depth=3, tol="0"),
        dict(counts=[1, 1, 1], max_depth=2, tol="0"),
        dict(targets=[Fraction(1, 4), Fraction(3, 4)], max_depth=2, tol="0"),
        dict(counts=[2, 3, 5], max_depth=3, tol=Fraction(1, 20)),
        dict(counts=[1, 2, 3], max_depth=3, tol=Fraction(1, 50)),
    ]

    def test_dp_matches_brute_force(self):
        for kw in self.CASES:
            tol = kw.pop("tol")
            spec = make_spec(tolerances=tol, **kw)
            dp = exact_optimize(spec, cross_check=False)
            self.assertTrue(dp.feasible, f"spec 应可行: {spec.to_dict()}")
            brute = brute_force_optimal(spec)
            self.assertIsNotNone(brute.best_cost, f"暴力应找到解: {spec.to_dict()}")
            self.assertEqual(
                dp.plan.cost, brute.best_cost,
                msg=f"DP={dp.plan.cost} vs brute={brute.best_cost} for {spec.to_dict()}",
            )
            # 快捷最优成本函数复算一致
            self.assertEqual(optimal_cost(spec), dp.plan.cost)

    def test_brute_respects_allow_retry_false(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        brute_all = brute_force_optimal(spec)
        self.assertEqual(brute_all.best_cost, Fraction(2))
        spec_nr = make_spec(counts=[1, 6], max_depth=3, tolerances="0",
                            allow_retry=False)
        # 枚举量 3^8=6561 在限内；禁止重试时没有任何字能满足零误差
        brute_nr = brute_force_optimal(spec_nr)
        self.assertEqual(brute_nr.words_enumerated, 6561)
        self.assertIsNone(brute_nr.best_cost)


class TestMonotonicityAndDeterminism(unittest.TestCase):
    def test_more_depth_does_not_increase_optimal_cost(self):
        spec2 = make_spec(counts=[1, 6], max_depth=2, tolerances=Fraction(1, 100))
        spec3 = make_spec(counts=[1, 6], max_depth=3, tolerances=Fraction(1, 100))
        spec4 = make_spec(counts=[1, 6], max_depth=4, tolerances=Fraction(1, 100))
        r2 = exact_optimize(spec2, cross_check=False)
        r3 = exact_optimize(spec3, cross_check=False)
        r4 = exact_optimize(spec4, cross_check=False)
        # L=2 在 eps=0.01 下可能仍无解；L=3 起必须有解
        self.assertTrue(r3.feasible)
        self.assertTrue(r4.feasible)
        c3, c4 = r3.plan.cost, r4.plan.cost
        self.assertLessEqual(c4, c3)
        if r2.feasible:
            self.assertLessEqual(c3, r2.plan.cost)

    def test_looser_tolerance_does_not_increase_cost(self):
        tight = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        loose = make_spec(counts=[1, 6], max_depth=3, tolerances=Fraction(1, 10))
        c_tight = exact_optimize(tight, cross_check=False).plan.cost
        c_loose = exact_optimize(loose, cross_check=False).plan.cost
        self.assertLessEqual(c_loose, c_tight)

    def test_deterministic_output(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0.001")
        p1 = exact_optimize(spec).plan
        p2 = exact_optimize(spec).plan
        self.assertEqual(p1.to_json(), p2.to_json())
        self.assertEqual(p1.certificate["dp_pair_combinations"],
                         p2.certificate["dp_pair_combinations"])

    def test_work_estimate_grows_with_depth_and_categories(self):
        s3k2 = make_spec(counts=[1, 6], max_depth=3)
        s4k2 = make_spec(counts=[1, 6], max_depth=4)
        s3k4 = make_spec(counts=[1, 2, 3, 4], max_depth=3)
        self.assertGreater(estimate_exact_work(s4k2), estimate_exact_work(s3k2))
        self.assertGreater(estimate_exact_work(s3k4), estimate_exact_work(s3k2))


class TestPlanCostRecompute(unittest.TestCase):
    def test_declared_cost_matches_independent_walk(self):
        spec = make_spec(counts=[2, 3, 5], max_depth=4, tolerances="0.02")
        plan = build_plan(spec, method="exact", cross_check=False)
        from noise_table import compute_metrics
        metrics = compute_metrics(plan.tree, spec.num_categories, spec.max_depth)
        self.assertEqual(metrics.expected_bits, plan.cost)
        self.assertEqual((metrics.K, metrics.N), (plan.K, plan.N))
        report = verify_tree(plan.tree, spec)
        self.assertEqual(report.metrics.expected_bits, plan.cost)
        self.assertTrue(report.accepted)


if __name__ == "__main__":
    unittest.main()
