"""整数除法与大域/负系数分支的专项测试。"""

import random
import unittest

from benchmark_compare import BenchmarkModel, Observation
from benchmark_compare.model import _ceil_div_pos, _floor_div


class IntegerDivisionTest(unittest.TestCase):
    def test_ceil_div_pos_matches_reference(self):
        rng = random.Random(424242)
        for _ in range(500):
            a = rng.randint(-10_000, 10_000)
            b = rng.randint(1, 10_000)
            expected = -((-a) // b)
            self.assertEqual(_ceil_div_pos(a, b), expected)
            # 上取整的定义性质
            self.assertGreaterEqual(_ceil_div_pos(a, b) * b, a)
            self.assertLess((_ceil_div_pos(a, b) - 1) * b, a)

    def test_floor_div_signed_denominator(self):
        rng = random.Random(434343)
        for _ in range(500):
            a = rng.randint(-10_000, 10_000)
            b_abs = rng.randint(1, 10_000)
            for b in (b_abs, -b_abs):
                self.assertEqual(_floor_div(a, b), a // b)

    def test_large_integers_exact(self):
        """超过浮点尾数范围的整数仍须精确，不能走 float 除法。"""
        big = 10**30
        self.assertEqual(_ceil_div_pos(big + 1, 3), -((-(big + 1)) // 3))
        self.assertEqual(_floor_div(big + 1, -3), (big + 1) // -3)


class NegativeCoefficientBranchTest(unittest.TestCase):
    def test_upper_bound_tightened_via_negative_k_cycle(self):
        """构造上界约束主导的实例，验证负 k_sum 分支把 d 夹到上界。"""
        # b in [0,1000], o in [0,10], d in [-100,100]
        model = BenchmarkModel(["m"], ["r"], 0, 1000, 0, 10, -100, 100)
        # 同轮精确 A=100、B=120 -> d 必须恰好为 20
        result = model.analyze(
            [
                Observation("m", "r", 100, treatment=False),
                Observation("m", "r", 120, treatment=True),
            ]
        )
        self.assertEqual((result.diff_min, result.diff_max), (20, 20))

    def test_wide_diff_domain_search_performance(self):
        """d 域很宽时参数搜索仍快速收敛，且逐 d 可行性结果一致。"""
        model = BenchmarkModel(["m1", "m2"], ["r1", "r2"], 0, 1000, 0, 50, -10_000, 10_000)
        observations = [
            Observation("m1", "r1", 500, err_low=5, err_high=5, treatment=False),
            Observation("m1", "r2", 520, err_low=5, err_high=5, treatment=True),
            Observation("m2", "r1", 480, err_low=5, err_high=5, treatment=True),
            Observation("m2", "r2", 470, err_low=5, err_high=5, treatment=False),
        ]
        result = model.analyze(observations)
        # 与逐 d 差分约束判断对账
        feasible = [
            d
            for d in range(-10_000, 10_001)
            if model._feasible(d)
        ]
        self.assertTrue(feasible)
        self.assertEqual(result.diff_min, feasible[0])
        self.assertEqual(result.diff_max, feasible[-1])
        self.assertEqual(result.width, len(feasible))


if __name__ == "__main__":
    unittest.main()
