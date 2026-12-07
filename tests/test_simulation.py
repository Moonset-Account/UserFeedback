"""本地合成公平位仿真：频率、期望位数与重试行为的实测核对。

全部使用标准库 random.Random 的固定种子或脚本位流，不接触任何外部系统。
"""

import itertools
import math
import unittest
from fractions import Fraction

from noise_table import (
    Leaf,
    Node,
    build_plan,
    make_spec,
    simulate_tree,
)


def interleave_retry_tree() -> Node:
    """根左 = 深度 1 的重试叶；根右 = 两个深度 2 的类别叶 (0,1)。

    L=2 网格下：n0=n1=1, retry_units=2, N=2, K=6, B=K/N=3。
    """
    return Node(
        Leaf.retry(),
        Node(Leaf.category(0), Leaf.category(1)),
    )


def zscore(emp: Fraction, exact: Fraction, n: int) -> float:
    p = float(exact)
    sd = math.sqrt(p * (1 - p) / n) if 0 < p < 1 else 0.0
    if sd == 0:
        return 0.0 if float(emp) == p else float("inf")
    return abs(float(emp) - p) / sd


class TestMonteCarloRareCase(unittest.TestCase):
    def test_rare_seventh_frequencies_and_bits(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        plan = build_plan(spec, method="exact")
        n = 60000
        sim = simulate_tree(plan.tree, 2, samples=n, seed=20261208)

        # 频率与精确 P_i 的偏差在 6 个二项标准差以内（固定种子实测远小于此）
        self.assertLess(zscore(sim.empirical_probabilities[0], Fraction(1, 7), n), 6.0)
        self.assertLess(zscore(sim.empirical_probabilities[1], Fraction(6, 7), n), 6.0)

        # 计入重试的平均取位数与精确 B=2 的相对偏差小于 3%
        emp_cost = sim.total_bits / n
        self.assertLess(abs(emp_cost - float(plan.cost)) / float(plan.cost), 0.03)

        # 重试尝试比例应接近精确重试质量 R = 1 - A = 1/8
        retry_rate = sim.retry_attempts / sim.attempts
        self.assertLess(abs(retry_rate - 1 / 8), 0.02)
        # 每次产出的尝试次数均值接近 1/A = 8/7
        self.assertAlmostEqual(sim.attempts / n, 8 / 7, delta=0.08)

    def test_accept_plan_with_simulation_passes(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        plan = build_plan(spec, method="exact")
        report = plan.verify(simulate=True, samples=40000, seed=7)
        self.assertTrue(report.accepted, report.issues)
        self.assertTrue(report.simulation_checks["frequency_all_ok"])
        self.assertTrue(report.simulation_checks["cost_ok"])


class TestMonteCarloInterleavedRetries(unittest.TestCase):
    def test_shallow_retry_interleaved_with_deep_categories(self):
        tree = interleave_retry_tree()
        n = 50000
        sim = simulate_tree(tree, 2, samples=n, seed=99)
        # 精确分布 (1/2,1/2)
        self.assertLess(zscore(sim.empirical_probabilities[0], Fraction(1, 2), n), 6.0)
        self.assertLess(zscore(sim.empirical_probabilities[1], Fraction(1, 2), n), 6.0)
        # 精确 B=3（浅重试便宜但接受率只有 1/2）
        emp_cost = sim.total_bits / n
        self.assertLess(abs(emp_cost - 3.0), 0.25)
        # 重试率接近 1/2（根左是重试叶，概率质量 1/2）
        self.assertLess(abs(sim.retry_attempts / sim.attempts - 0.5), 0.02)

    def test_deterministic_leaf_uses_zero_bits(self):
        tree = Leaf.category(0)
        sim = simulate_tree(tree, 1, samples=1000, seed=1)
        self.assertEqual(sim.category_counts, [1000])
        self.assertEqual(sim.total_bits, 0)
        self.assertEqual(sim.attempts, 1000)
        self.assertEqual(sim.retry_attempts, 0)


class TestSyntheticBitPattern(unittest.TestCase):
    def test_alternating_bits_reproduce_expected_outputs(self):
        # 用全局交替位源跑大量样本，验证模拟器确实按位驱动且重启计数正确
        tree = Node(Leaf.category(0), Leaf.category(1))
        bits = itertools.cycle((0, 1))
        sim = simulate_tree(tree, 2, samples=10000,
                            bit_source=lambda: next(bits))
        # 每次尝试恰好 1 位；交替序列下两类各约一半
        self.assertEqual(sim.total_bits, 10000)
        self.assertEqual(sim.attempts, 10000)
        self.assertAlmostEqual(sim.category_counts[0] / 10000, 0.5, delta=0.02)


if __name__ == "__main__":
    unittest.main()
