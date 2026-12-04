"""舍入规则与逐代舍入语义的测试。"""

from __future__ import annotations

import unittest
from fractions import Fraction

from copysource import Offset, apply_path, apply_steps, round_half_up
from copysource.model import CandidatePath, Machine


class RoundHalfUpTest(unittest.TestCase):
    def test_integers_unchanged(self):
        for value in (0, 1, -1, 10**9):
            self.assertEqual(round_half_up(value), value)

    def test_flat_ties_round_toward_positive_infinity(self):
        self.assertEqual(round_half_up(Fraction(5, 2)), 3)
        self.assertEqual(round_half_up(Fraction(-5, 2)), -2)
        self.assertEqual(round_half_up(Fraction(1, 2)), 1)
        self.assertEqual(round_half_up(Fraction(-1, 2)), 0)

    def test_ordinary_rounding(self):
        self.assertEqual(round_half_up(Fraction(7, 3)), 2)   # 2.333...
        self.assertEqual(round_half_up(Fraction(8, 3)), 3)   # 2.666...
        self.assertEqual(round_half_up(Fraction(-7, 3)), -2)
        self.assertEqual(round_half_up(Fraction(-8, 3)), -3)

    def test_accepts_string_and_tuple(self):
        self.assertEqual(round_half_up("5/2"), 3)
        self.assertEqual(round_half_up((5, 2)), 3)

    def test_rejects_float_and_bool(self):
        with self.assertRaises(TypeError):
            round_half_up(2.5)
        with self.assertRaises(TypeError):
            round_half_up(True)


class SuccessiveRoundingTest(unittest.TestCase):
    """题面要求“同一机器连过两次要逐次舍入”，不能把倍率合并。"""

    def setUp(self):
        self.m = Machine("half", Fraction(3, 2), Fraction(3, 2))
        self.p = CandidatePath("twice", (self.m, self.m))

    def test_two_generations_differ_from_one_shot_scaling(self):
        # 1 -> round(1.5)=2 -> round(2*1.5)=3
        self.assertEqual(apply_path(self.p, Fraction(1), Fraction(1)), (3, 3))
        # 若把倍率乘起来一次舍入：round(1*9/4)=round(2.25)=2，差一。
        self.assertEqual(round_half_up(Fraction(1) * Fraction(9, 4)), 2)

    def test_each_generation_rounds_independently(self):
        steps = (
            (Fraction(3, 2), Fraction(3, 2), Offset()),
            (Fraction(3, 2), Fraction(3, 2), Offset()),
        )
        self.assertEqual(
            apply_steps(Fraction(10), Fraction(10), steps), (23, 23)
        )
        self.assertEqual(
            apply_steps(Fraction(10), Fraction(10), steps[:1]), (15, 15)
        )

    def test_offsets_are_integers_only_and_after_rounding(self):
        with self.assertRaises(ValueError):
            Offset(Fraction(1, 2), 0)

    def test_mixed_axis_scaling_and_offsets(self):
        a = Machine("a", Fraction(4, 3), Fraction(2, 1))
        b = Machine("b", Fraction(3, 4), Fraction(1, 2))
        p = CandidatePath(
            "p", (a, b), (Offset(3, -2), Offset(-1, 5))
        )
        # x: 9 -> round(12)=12 +3 =15 -> 15*3/4=11.25 -> 11 -1 = 10
        # y: 7 -> round(14)=14 -2 =12 -> 12*1/2=6 -> 6 +5 = 11
        self.assertEqual(apply_path(p, Fraction(9), Fraction(7)), (10, 11))


if __name__ == "__main__":
    unittest.main()
