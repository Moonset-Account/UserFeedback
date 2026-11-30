"""Tests for the exact rounding rules."""

import unittest
from fractions import Fraction

from exposure_judge.rounding import ROUNDING_RULES, clamp, round_value
from tests.brute_force import ref_round


class RoundValueTests(unittest.TestCase):
    def test_unknown_rule_rejected(self):
        with self.assertRaises(ValueError):
            round_value(Fraction(1, 2), "bankers")

    def test_integers_are_unchanged(self):
        for rule in ROUNDING_RULES:
            for value in (-4095, -1, 0, 1, 37, 4095):
                self.assertEqual(round_value(Fraction(value), rule), value,
                                 msg=f"{rule=} {value=}")

    def test_positive_half_ties(self):
        cases = {
            "half_up": 3,
            "half_down": 2,
            "half_even": 2,   # 2 is even
            "floor": 2,
            "ceil": 3,
            "truncate": 2,
        }
        for rule, expected in cases.items():
            self.assertEqual(round_value(Fraction(5, 2), rule), expected,
                             msg=rule)

    def test_negative_half_ties(self):
        cases = {
            "half_up": -2,     # ties toward +infinity
            "half_down": -3,   # ties toward -infinity
            "half_even": -2,   # -2 is even
            "floor": -3,
            "ceil": -2,
            "truncate": -2,
        }
        for rule, expected in cases.items():
            self.assertEqual(round_value(Fraction(-5, 2), rule), expected,
                             msg=rule)

    def test_further_half_ties(self):
        self.assertEqual(round_value(Fraction(7, 2), "half_even"), 4)
        self.assertEqual(round_value(Fraction(-7, 2), "half_even"), -4)
        self.assertEqual(round_value(Fraction(9, 2), "half_even"), 4)
        self.assertEqual(round_value(Fraction(5, 2), "half_up"), 3)
        self.assertEqual(round_value(Fraction(-5, 2), "half_down"), -3)

    def test_non_ties_round_to_nearest(self):
        for rule in ("half_up", "half_down", "half_even"):
            self.assertEqual(round_value(Fraction(7, 3), rule), 2)
            self.assertEqual(round_value(Fraction(8, 3), rule), 3)
            self.assertEqual(round_value(Fraction(-7, 3), rule), -2)
            self.assertEqual(round_value(Fraction(-8, 3), rule), -3)

    def test_half_up_equals_floor_plus_a_half(self):
        for numerator in range(-21, 22):
            value = Fraction(numerator, 4)
            expected = (value + Fraction(1, 2)).numerator // (
                value + Fraction(1, 2)
            ).denominator
            self.assertEqual(round_value(value, "half_up"), expected)

    def test_matches_independent_reference_on_dense_grid(self):
        values = [Fraction(n, d) for d in (1, 2, 3, 4, 6, 8)
                  for n in range(-40, 41)]
        for rule in ROUNDING_RULES:
            for value in values:
                self.assertEqual(
                    round_value(value, rule), ref_round(value, rule),
                    msg=f"{rule=} {value=}",
                )


class ClampTests(unittest.TestCase):
    def test_clamps_both_ends(self):
        self.assertEqual(clamp(-5, 16, 4080), 16)
        self.assertEqual(clamp(5000, 16, 4080), 4080)
        self.assertEqual(clamp(2000, 16, 4080), 2000)

    def test_equal_bounds(self):
        self.assertEqual(clamp(10, 7, 7), 7)


if __name__ == "__main__":
    unittest.main()
