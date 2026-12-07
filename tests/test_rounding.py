"""Exact integer rounding tests, including the stipulated -11/2 boundaries."""

import unittest
from fractions import Fraction

from sourceattr.rounding import (
    ROUND_CEIL,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_TRUNC,
    round_value,
)


class RoundingTest(unittest.TestCase):
    def test_integers_are_unchanged_by_every_rule(self):
        for rule in (
            ROUND_FLOOR,
            ROUND_CEIL,
            ROUND_TRUNC,
            ROUND_HALF_UP,
            ROUND_HALF_EVEN,
        ):
            for n in (-5, 0, 7):
                with self.subTest(rule=rule, n=n):
                    self.assertEqual(round_value(Fraction(n), rule), n)

    def test_floor_and_ceil(self):
        self.assertEqual(round_value(Fraction(7, 3), ROUND_FLOOR), 2)
        self.assertEqual(round_value(Fraction(-7, 3), ROUND_FLOOR), -3)
        self.assertEqual(round_value(Fraction(7, 3), ROUND_CEIL), 3)
        self.assertEqual(round_value(Fraction(-7, 3), ROUND_CEIL), -2)

    def test_truncation_toward_zero(self):
        self.assertEqual(round_value(Fraction(7, 3), ROUND_TRUNC), 2)
        self.assertEqual(round_value(Fraction(-7, 3), ROUND_TRUNC), -2)

    def test_half_up_breaks_ties_away_from_zero(self):
        self.assertEqual(round_value(Fraction(11, 2), ROUND_HALF_UP), 6)
        self.assertEqual(round_value(Fraction(-11, 2), ROUND_HALF_UP), -6)
        # -11/2 is the exact boundary the problem statement calls out.
        self.assertEqual(round_value(Fraction(-11, 2), ROUND_FLOOR), -6)
        self.assertEqual(round_value(Fraction(-11, 2), ROUND_CEIL), -5)
        self.assertEqual(round_value(Fraction(-11, 2), ROUND_TRUNC), -5)

    def test_half_even_breaks_ties_to_even_neighbour(self):
        self.assertEqual(round_value(Fraction(11, 2), ROUND_HALF_EVEN), 6)
        self.assertEqual(round_value(Fraction(-11, 2), ROUND_HALF_EVEN), -6)
        self.assertEqual(round_value(Fraction(9, 2), ROUND_HALF_EVEN), 4)
        self.assertEqual(round_value(Fraction(-9, 2), ROUND_HALF_EVEN), -4)

    def test_half_even_away_from_ties_rounds_nearest(self):
        # 7/3 = 2.333..., -7/3 = -2.333...
        self.assertEqual(round_value(Fraction(7, 3), ROUND_HALF_EVEN), 2)
        self.assertEqual(round_value(Fraction(-7, 3), ROUND_HALF_EVEN), -2)
        # 8/3 = 2.666...
        self.assertEqual(round_value(Fraction(8, 3), ROUND_HALF_EVEN), 3)
        self.assertEqual(round_value(Fraction(-8, 3), ROUND_HALF_EVEN), -3)

    def test_unknown_rule_is_rejected(self):
        with self.assertRaises(ValueError):
            round_value(Fraction(1, 2), "no_such_rule")


if __name__ == "__main__":
    unittest.main()
