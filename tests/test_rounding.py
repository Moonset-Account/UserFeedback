"""Unit tests for rounding primitives and feasible-sum intervals."""

import unittest

from amount_migration import (
    MidpointRule,
    feasible_sum_bounds,
    parse_decimal_amount,
    round_to_scale,
    sum_is_consistent,
)


class RoundingTests(unittest.TestCase):
    def test_half_up_basic_and_midpoint(self):
        rule = MidpointRule.HALF_UP
        self.assertEqual(round_to_scale(0, 10, rule), 0)
        self.assertEqual(round_to_scale(4, 10, rule), 0)
        self.assertEqual(round_to_scale(5, 10, rule), 10)  # midpoint -> up
        self.assertEqual(round_to_scale(6, 10, rule), 10)
        self.assertEqual(round_to_scale(15, 10, rule), 20)
        self.assertEqual(round_to_scale(14, 10, rule), 10)

    def test_half_down_basic_and_midpoint(self):
        rule = MidpointRule.HALF_DOWN
        self.assertEqual(round_to_scale(4, 10, rule), 0)
        self.assertEqual(round_to_scale(5, 10, rule), 0)  # midpoint -> down
        self.assertEqual(round_to_scale(6, 10, rule), 10)
        self.assertEqual(round_to_scale(15, 10, rule), 10)

    def test_half_even_bankers_rule(self):
        rule = MidpointRule.HALF_EVEN
        self.assertEqual(round_to_scale(5, 10, rule), 0)    # 0 even
        self.assertEqual(round_to_scale(15, 10, rule), 20)  # 2 even
        self.assertEqual(round_to_scale(25, 10, rule), 20)  # 2 even
        self.assertEqual(round_to_scale(35, 10, rule), 40)
        self.assertEqual(round_to_scale(4, 10, rule), 0)
        self.assertEqual(round_to_scale(6, 10, rule), 10)

    def test_odd_scale_has_no_integer_midpoint(self):
        for rule in MidpointRule:
            self.assertEqual(round_to_scale(1, 3, rule), 0)
            self.assertEqual(round_to_scale(2, 3, rule), 3)
            self.assertEqual(round_to_scale(4, 3, rule), 3)
            self.assertEqual(round_to_scale(5, 3, rule), 6)

    def test_negative_inputs_are_total_on_the_integer_line(self):
        self.assertEqual(round_to_scale(-5, 10, MidpointRule.HALF_UP), 0)
        self.assertEqual(round_to_scale(-5, 10, MidpointRule.HALF_DOWN), -10)
        self.assertEqual(round_to_scale(-15, 10, MidpointRule.HALF_EVEN), -20)
        self.assertEqual(round_to_scale(-25, 10, MidpointRule.HALF_EVEN), -20)
        self.assertEqual(round_to_scale(-4, 10, MidpointRule.HALF_UP), 0)

    def test_scale_one_is_identity(self):
        for rule in MidpointRule:
            for x in (-7, 0, 3, 100):
                self.assertEqual(round_to_scale(x, 1, rule), x)


class FeasibleSumTests(unittest.TestCase):
    def _check_by_enumeration(self, recorded, s, rule, span=80):
        low, high, excluded = feasible_sum_bounds(recorded, s, rule)
        for raw in range(recorded - span, recorded + span + 1):
            expected = round_to_scale(raw, s, rule) == recorded
            got = low <= raw <= high and raw not in excluded
            self.assertEqual(
                got, expected, f"raw={raw} recorded={recorded} s={s} rule={rule}"
            )

    def test_half_up_interval_by_enumeration(self):
        for recorded in (0, 10, 20, 50):
            self._check_by_enumeration(recorded, 10, MidpointRule.HALF_UP)
        for recorded in (0, 9, 18):
            self._check_by_enumeration(recorded, 9, MidpointRule.HALF_UP, span=60)

    def test_half_down_interval_by_enumeration(self):
        for recorded in (0, 10, 30):
            self._check_by_enumeration(recorded, 10, MidpointRule.HALF_DOWN)
        for recorded in (0, 6, 12):
            self._check_by_enumeration(recorded, 6, MidpointRule.HALF_DOWN, span=60)

    def test_half_even_endpoint_exclusion(self):
        # s=10, recorded=10 (odd quotient q=1): both neighbouring multiples
        # are even, so both ties 5 and 15 leave T's cell.
        low, high, excluded = feasible_sum_bounds(10, 10, MidpointRule.HALF_EVEN)
        self.assertEqual((low, high), (5, 15))
        self.assertEqual(set(excluded), {5, 15})
        self.assertFalse(sum_is_consistent(5, 10, 10, MidpointRule.HALF_EVEN))
        self.assertFalse(sum_is_consistent(15, 10, 10, MidpointRule.HALF_EVEN))
        self.assertTrue(sum_is_consistent(6, 10, 10, MidpointRule.HALF_EVEN))
        self.assertTrue(sum_is_consistent(14, 10, 10, MidpointRule.HALF_EVEN))

    def test_half_even_even_quotient_keeps_both_ties(self):
        # s=10, recorded=20 (even quotient q=2): T is even, so it wins both
        # adjacent ties; no point of the envelope is excluded.
        low, high, excluded = feasible_sum_bounds(20, 10, MidpointRule.HALF_EVEN)
        self.assertEqual((low, high), (15, 25))
        self.assertEqual(excluded, frozenset())
        self.assertTrue(sum_is_consistent(15, 20, 10, MidpointRule.HALF_EVEN))
        self.assertTrue(sum_is_consistent(25, 20, 10, MidpointRule.HALF_EVEN))
        self._check_by_enumeration(20, 10, MidpointRule.HALF_EVEN)

    def test_half_even_zero_recorded_interval(self):
        # q=0 even: T=0 wins both ties, nothing excluded.
        low, high, excluded = feasible_sum_bounds(0, 10, MidpointRule.HALF_EVEN)
        self.assertEqual((low, high), (-5, 5))
        self.assertEqual(excluded, frozenset())
        self._check_by_enumeration(0, 10, MidpointRule.HALF_EVEN)

    def test_half_up_envelope_representation(self):
        low, high, excluded = feasible_sum_bounds(0, 10, MidpointRule.HALF_UP)
        self.assertEqual((low, high), (-5, 5))
        # Half-up: -5 rounds up into 0 (kept); +5 rounds up to 10 (excluded).
        self.assertEqual(set(excluded), {5})
        self.assertTrue(sum_is_consistent(-5, 0, 10, MidpointRule.HALF_UP))
        self.assertFalse(sum_is_consistent(5, 0, 10, MidpointRule.HALF_UP))
        self._check_by_enumeration(0, 10, MidpointRule.HALF_UP)

    def test_half_down_envelope_representation(self):
        low, high, excluded = feasible_sum_bounds(0, 10, MidpointRule.HALF_DOWN)
        self.assertEqual((low, high), (-5, 5))
        # Half-down: -5 rounds down to -10 (excluded); +5 rounds down to 0.
        self.assertEqual(set(excluded), {-5})
        self.assertFalse(sum_is_consistent(-5, 0, 10, MidpointRule.HALF_DOWN))
        self.assertTrue(sum_is_consistent(5, 0, 10, MidpointRule.HALF_DOWN))
        self._check_by_enumeration(0, 10, MidpointRule.HALF_DOWN)

    def test_half_even_odd_scale_matches_enumeration(self):
        for recorded in (0, 7, 21):
            self._check_by_enumeration(recorded, 7, MidpointRule.HALF_EVEN, span=60)

    def test_consistency_helper(self):
        self.assertTrue(sum_is_consistent(5, 10, 10, MidpointRule.HALF_UP))
        self.assertFalse(sum_is_consistent(5, 10, 10, MidpointRule.HALF_DOWN))

    def test_recorded_must_be_multiple_of_scale(self):
        with self.assertRaises(ValueError):
            feasible_sum_bounds(7, 10, MidpointRule.HALF_UP)


class DecimalParsingTests(unittest.TestCase):
    def test_fixed_point_parsing(self):
        self.assertEqual(parse_decimal_amount("12.34", 2), 1234)
        self.assertEqual(parse_decimal_amount("12.3", 2), 1230)
        self.assertEqual(parse_decimal_amount("12", 2), 1200)
        self.assertEqual(parse_decimal_amount("0.01", 2), 1)
        self.assertEqual(parse_decimal_amount("-3.50", 2), -350)

    def test_too_many_fraction_digits_rejected(self):
        with self.assertRaises(ValueError):
            parse_decimal_amount("1.234", 2)

    def test_garbage_rejected(self):
        for bad in ("", "  ", "1e3", "1.2.3", "abc"):
            with self.assertRaises(ValueError):
                parse_decimal_amount(bad, 2)


if __name__ == "__main__":
    unittest.main()
