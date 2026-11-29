"""Tests for exact rational arithmetic and width rules (aggmerge.ratio)."""

import unittest
from fractions import Fraction

from aggmerge.ratio import (
    ROUNDING_MODES,
    RatioError,
    RoundingError,
    ZeroWeightError,
    normalize,
    ratio_value,
    ratio_width,
    round_to_grid,
    signed_bit_width,
)


class SignedBitWidthTests(unittest.TestCase):
    def test_boundaries(self):
        cases = [
            (0, 1),
            (1, 2),
            (-1, 1),
            (63, 7),
            (64, 8),
            (127, 8),
            (128, 9),
            (-127, 8),
            (-128, 8),
            (-129, 9),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(signed_bit_width(value), expected)

    def test_symmetric_at_positive_edges(self):
        # Two's-complement is asymmetric: +2^(k-1) needs one more bit than
        # -2^(k-1), which is the entire point of the convention.
        for k in range(1, 12):
            negative = -(1 << (k - 1))
            positive = 1 << (k - 1)
            self.assertEqual(signed_bit_width(negative), k)
            self.assertEqual(signed_bit_width(positive), k + 1)

    def test_rejects_bool_and_float(self):
        for bad in (True, False, 1.0):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    signed_bit_width(bad)


class NormalizeTests(unittest.TestCase):
    def test_reduces_common_factors(self):
        self.assertEqual(normalize(2, 4), (1, 2))
        self.assertEqual(normalize(-6, 8), (-3, 4))
        self.assertEqual(normalize(0, 5), (0, 1))

    def test_sign_moves_to_numerator(self):
        self.assertEqual(normalize(3, -4), (-3, 4))
        self.assertEqual(normalize(-3, -4), (3, 4))

    def test_zero_weight_is_no_value(self):
        with self.assertRaises(ZeroWeightError):
            normalize(1, 0)
        with self.assertRaises(ZeroWeightError):
            ratio_width(0, 0)

    def test_reduction_shrinks_width(self):
        # 96/128 reduces to 3/4: width 9 (96 -> 8 bits, 128 -> 9 bits)
        # becomes width 4 (3 -> 3 bits, 4 -> 4 bits).
        self.assertEqual(ratio_width(96, 128), 4)
        self.assertEqual(ratio_width(5, 8), 5)  # 5 -> 4 bits, 8 -> 5 bits
        self.assertEqual(ratio_value(96, 128), Fraction(3, 4))

    def test_reduction_happens_before_width_check(self):
        # Unreduced 30000/40000 has 16-bit terms; reduced 3/4 is width 4.
        self.assertEqual(ratio_width(30000, 40000), 4)
        # 29600/40000 = 37/50, whose 37 needs 7 bits.
        self.assertEqual(ratio_width(29600, 40000), 7)


class RoundToGridTests(unittest.TestCase):
    def test_half_even(self):
        cases = [
            (Fraction(1, 2), Fraction(0)),
            (Fraction(3, 2), Fraction(2)),
            (Fraction(5, 2), Fraction(2)),
            (Fraction(-1, 2), Fraction(0)),
            (Fraction(-3, 2), Fraction(-2)),
            (Fraction(-5, 2), Fraction(-2)),
            (Fraction(7, 2), Fraction(4)),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(round_to_grid(value), expected)

    def test_all_modes_on_the_same_tie(self):
        value = Fraction(5, 2)
        expectations = {
            "half_even": Fraction(2),
            "half_away_from_zero": Fraction(3),
            "half_toward_zero": Fraction(2),
            "toward_zero": Fraction(2),
            "away_from_zero": Fraction(3),
            "floor": Fraction(2),
            "ceiling": Fraction(3),
        }
        for mode, expected in expectations.items():
            with self.subTest(mode=mode):
                self.assertEqual(round_to_grid(value, mode=mode), expected)

    def test_negative_tie_modes(self):
        value = Fraction(-5, 2)
        expectations = {
            "half_even": Fraction(-2),
            "half_away_from_zero": Fraction(-3),
            "half_toward_zero": Fraction(-2),
            "toward_zero": Fraction(-2),
            "away_from_zero": Fraction(-3),
            "floor": Fraction(-3),
            "ceiling": Fraction(-2),
        }
        for mode, expected in expectations.items():
            with self.subTest(mode=mode):
                self.assertEqual(round_to_grid(value, mode=mode), expected)

    def test_quantum(self):
        self.assertEqual(
            round_to_grid(Fraction(-1, 119), Fraction(1, 10000)),
            Fraction(-84, 10000),
        )
        # 20 steps of 1/6 is exactly 10/3.
        self.assertEqual(
            round_to_grid(Fraction(10, 3), Fraction(1, 6)),
            Fraction(10, 3),
        )
        # 27/2 = 13.5 steps: half-even picks 14 steps = 7/3.
        self.assertEqual(
            round_to_grid(Fraction(9, 4), Fraction(1, 6)),
            Fraction(7, 3),
        )
        # 7/3 = 14 steps exactly.
        self.assertEqual(
            round_to_grid(Fraction(7, 3), Fraction(1, 6)),
            Fraction(7, 3),
        )

    def test_quantum_must_be_positive(self):
        for quantum in (Fraction(0), Fraction(-1, 2)):
            with self.subTest(quantum=quantum):
                with self.assertRaises(RoundingError):
                    round_to_grid(Fraction(1), quantum)

    def test_unknown_mode(self):
        with self.assertRaises(RoundingError):
            round_to_grid(Fraction(1), mode="banker")

    def test_no_float_input(self):
        with self.assertRaises(TypeError):
            round_to_grid(0.5)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            round_to_grid(Fraction(1), 0.5)  # type: ignore[arg-type]

    def test_modes_are_complete(self):
        self.assertEqual(
            set(ROUNDING_MODES),
            {
                "half_even",
                "half_away_from_zero",
                "half_toward_zero",
                "toward_zero",
                "away_from_zero",
                "floor",
                "ceiling",
            },
        )


class RatioValueTests(unittest.TestCase):
    def test_denominator_normalised_positive(self):
        self.assertEqual(ratio_value(-6, -8), Fraction(3, 4))
        self.assertEqual(normalize(-6, -8), (3, 4))


if __name__ == "__main__":
    unittest.main()
