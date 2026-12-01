import unittest
from fractions import Fraction

from revocable.core import (
    EmptyWindowError,
    GroupStat,
    fit_ridge,
    missing_mask,
)

P = 3


def stat_of(features, response):
    mask = missing_mask(features)
    return GroupStat.for_observation(mask, features, response)


class TestGroupStat(unittest.TestCase):
    def test_add_and_subtract_roundtrip(self):
        a = stat_of((1, None, 2), 5)
        b = stat_of((3, None, 4), 7)
        merged = GroupStat(mask=a.mask)
        merged.add(a)
        merged.add(b)
        self.assertEqual(merged.n, 2)
        self.assertEqual(merged.sums[0], Fraction(4))
        self.assertEqual(merged.sums[2], Fraction(6))
        self.assertEqual(merged.response_sum, Fraction(12))
        self.assertEqual(merged.quadratics[(0, 2)], Fraction(14))  # 1*2+3*4
        self.assertEqual(merged.cross_xy[2], Fraction(38))        # 2*5+4*7

        merged.subtract(b)
        self.assertEqual(merged.n, 1)
        self.assertEqual(merged.sums[0], Fraction(1))
        self.assertEqual(merged.response_sum, Fraction(5))
        merged.subtract(a)
        self.assertEqual((merged.n, merged.sums, merged.quadratics,
                          merged.cross_xy, merged.response_sum),
                         (0, {}, {}, {}, Fraction(0)))

    def test_mask_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            stat_of((1, 2, 3), 1).add(stat_of((1, None, 3), 1))

    def test_subtract_more_than_held_rejected(self):
        with self.assertRaises(ValueError):
            GroupStat(mask=(0,)).subtract(stat_of((1, None, None), 1))

    def test_float_rejected(self):
        with self.assertRaises(TypeError):
            stat_of((0.5, None, None), 1)


class TestFitRidge(unittest.TestCase):
    def test_empty_groups_raise(self):
        with self.assertRaises(EmptyWindowError):
            fit_ridge([], P, 1)
        with self.assertRaises(EmptyWindowError):
            fit_ridge([GroupStat(mask=(0,))], P, 1)

    def test_nonpositive_penalty_rejected(self):
        g = stat_of((1, 2, 3), 1)
        with self.assertRaises(ValueError):
            fit_ridge([g], P, 0)
        with self.assertRaises(ValueError):
            fit_ridge([g], P, Fraction(-1, 2))

    def test_single_observation_gives_ridge_shrinkage(self):
        # 单观测：中心化后全为零，斜率被 λ 收缩为 0，截距等于响应。
        g = stat_of((2, 3, 4), 7)
        model = fit_ridge([g], P, Fraction(1, 10))
        self.assertEqual(model.coef, (Fraction(0),) * P)
        self.assertEqual(model.intercept, Fraction(7))
        self.assertEqual(model.means, (Fraction(2), Fraction(3), Fraction(4)))
        self.assertEqual(model.n_observations, 1)

    def test_all_missing_column_fills_zero_and_zero_coef(self):
        g1 = stat_of((1, None, 2), 3)
        g2 = stat_of((3, None, 4), 5)
        model = fit_ridge([g1, g2], P, 1)
        # 中间列全缺：填充值约定为零，中心化后仍为零 → 斜率精确为零。
        self.assertEqual(model.means[1], Fraction(0))
        self.assertEqual(model.coef[1], Fraction(0))
        self.assertEqual(model.means[0], Fraction(2))
        self.assertEqual(model.means[2], Fraction(3))

    def test_two_complete_observations_exact_values(self):
        # 两点 (x=0,y=1) 与 (x=2,y=3)，单特征，λ=1。
        # 均值 μ=1, ȳ=2；中心化 x=[-1,1], yc=[-1,1]
        # Xc'Xc=2, +λ=3；Xc'yc=2 → β=2/3；β0 = 2 - 1*(2/3) = 4/3
        g1 = stat_of((0, None, None), 1)
        g2 = stat_of((2, None, None), 3)
        model = fit_ridge([g1, g2], 1, 1)
        self.assertEqual(model.coef[0], Fraction(2, 3))
        self.assertEqual(model.intercept, Fraction(4, 3))
        # 预测：x=2 → 4/3 + 4/3 = 8/3；缺失按均值 1 填补 → 4/3+2/3=2
        self.assertEqual(model.predict((2,)), Fraction(8, 3))
        self.assertEqual(model.predict((None,)), Fraction(2))

    def test_missing_pattern_groups_match_pooled_math(self):
        # 两个不同缺失模式的分组合并拟合，结果应等于把四条观测放一起。
        g_a1 = stat_of((1, 2, None), 4)
        g_a2 = stat_of((3, 6, None), 8)
        g_b1 = stat_of((5, None, 1), 2)
        g_b2 = stat_of((7, None, 3), 6)
        model = fit_ridge([g_a1, g_a2, g_b1, g_b2], P, Fraction(2, 5))

        # 手工核均值：列0=(1+3+5+7)/4=4；列1=(2+6)/2=4；列2=(1+3)/2=2
        self.assertEqual(model.means, (Fraction(4), Fraction(4), Fraction(2)))
        # 预测应为 Fraction 类型且确定性可复算
        pred = model.predict((None, None, None))
        self.assertIsInstance(pred, Fraction)
        self.assertEqual(pred, model.intercept + sum(
            model.coef[j] * model.means[j] for j in range(P)))


if __name__ == "__main__":
    unittest.main()
