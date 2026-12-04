"""正向模型与真实作用次序的单元测试（含人工手算交叉复核）。"""

import unittest
from fractions import Fraction

from polarization_audit import Layer, reading_intensity

from tests.scenario import (
    M0,
    M1,
    M2,
    build_layers,
)


class ForwardModelTest(unittest.TestCase):
    def setUp(self):
        self.layers = build_layers()
        self.orient = {0: 0, 1: 0, 2: 0}
        self.v = (1, 0)
        self.a = (1, 1)

    def test_hand_checked_single_layer_intensities(self):
        # L0 v = (1,0)，a· =1，平方 1
        self.assertEqual(
            reading_intensity(
                self.layers, (0, 1, 2), [0], self.v, self.a, "R", self.orient
            ),
            Fraction(1),
        )
        # L1 v = (1,1)，a· =2，平方 4
        self.assertEqual(
            reading_intensity(
                self.layers, (0, 1, 2), [1], self.v, self.a, "R", self.orient
            ),
            Fraction(4),
        )
        # L2 v = (0,-1)，a· = -1，平方 1（读数先平方，符号被消去）
        self.assertEqual(
            reading_intensity(
                self.layers, (0, 1, 2), [2], self.v, self.a, "R", self.orient
            ),
            Fraction(1),
        )

    def test_ordering_chain_acts_in_real_sequence(self):
        """两层链路：先穿过的层先作用，总矩阵为 M_last @ M_first。"""
        two_layers = [
            Layer(0, {"R": [M0]}),
            Layer(1, {"R": [M1]}),
        ]
        orient = {0: 0, 1: 0}
        # 次序 (0,1)：M1@M0 作用于 (1,0) -> (1,1)，a·=2，平方 4
        self.assertEqual(
            reading_intensity(two_layers, (0, 1), [0, 1], (1, 0), (1, 1), "R", orient),
            Fraction(4),
        )
        # 次序 (1,0)：M0@M1 作用于 (1,0) -> (2,1)，a·=3，平方 9
        self.assertEqual(
            reading_intensity(two_layers, (1, 0), [0, 1], (1, 0), (1, 1), "R", orient),
            Fraction(9),
        )

    def test_reversed_order_is_physically_different(self):
        i_021 = reading_intensity(
            self.layers, (0, 2, 1), [0, 1, 2], self.v, self.a, "R", self.orient
        )
        i_120 = reading_intensity(
            self.layers, (1, 2, 0), [0, 1, 2], self.v, self.a, "R", self.orient
        )
        # 读数表：021 全穿层 I=1，120 全穿层 I=1；改用 (1,2) 子路径区分
        i_sub_021 = reading_intensity(
            self.layers, (0, 2, 1), [1, 2], self.v, self.a, "R", self.orient
        )
        i_sub_120 = reading_intensity(
            self.layers, (1, 2, 0), [1, 2], self.v, self.a, "R", self.orient
        )
        self.assertEqual(i_021, Fraction(1))
        self.assertEqual(i_120, Fraction(1))
        self.assertEqual(i_sub_021, Fraction(1))
        self.assertEqual(i_sub_120, Fraction(0))
        self.assertNotEqual(i_sub_021, i_sub_120)

    def test_layers_not_on_path_are_skipped(self):
        # 只穿过 L1 时，无论 L1 在全局次序中处于什么位置，强度都应相同。
        values = {
            reading_intensity(
                self.layers, order, [1], self.v, self.a, "R", self.orient
            )
            for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2))
        }
        self.assertEqual(values, {Fraction(4)})

    def test_empty_path_is_identity_baseline(self):
        # path 为空 => M=I => I = (a·v)^2，与次序无关。
        values = {
            reading_intensity(
                self.layers, order, [], (1, 2), (3, 4), "R", self.orient
            )
            for order in ((0, 1, 2), (2, 0, 1))
        }
        # a·v = 3*1 + 4*2 = 11，平方 121
        self.assertEqual(values, {Fraction(121)})

    def test_fraction_matrices_exact_arithmetic(self):
        from tests.scenario import half_scale_layer

        layer = half_scale_layer()
        # M = diag(1/2, 2)，v=(1,0)，a=(1,0)：标量 1/2，平方 1/4
        intensity = reading_intensity(
            [layer], ("H",), ["H"], (1, 0), (1, 0), "R", {"H": 0}
        )
        self.assertEqual(intensity, Fraction(1, 4))
        self.assertIsInstance(intensity, Fraction)

    def test_rotation_matrix_values(self):
        # M2 = [[0,1],[-1,0]] 直接复核
        self.assertEqual(M2, ((0, 1), (-1, 0)))
        self.assertEqual(M0, ((1, 1), (0, 1)))
        self.assertEqual(M1, ((1, 0), (1, 1)))


if __name__ == "__main__":
    unittest.main()
