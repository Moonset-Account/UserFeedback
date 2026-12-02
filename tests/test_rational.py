"""Exact rational arithmetic tests."""

import unittest
from decimal import Decimal
from fractions import Fraction

from adapter_packager import Rational


class RationalConstructionTest(unittest.TestCase):
    def test_integer_string_and_fraction_inputs_agree(self):
        self.assertEqual(Rational(3), Rational("3"))
        self.assertEqual(Rational("6/4"), Rational(Fraction(3, 2)))
        self.assertEqual(Rational(Decimal("0.5")), Rational("1/2"))
        self.assertEqual(Rational(), Rational(0))

    def test_decimal_string_is_exact_not_binary(self):
        value = Rational("0.1")
        self.assertEqual(value.numerator, 1)
        self.assertEqual(value.denominator, 10)
        self.assertEqual(value + value + value + value + value + value +
                         value + value + value + value, Rational(1))

    def test_bad_literals_rejected(self):
        for literal in ("", "abc", "1/0"):
            with self.assertRaises(ValueError):
                Rational(literal)

    def test_float_inputs_are_refused(self):
        with self.assertRaises(TypeError):
            Rational(0.5)


class RationalArithmeticTest(unittest.TestCase):
    def test_arithmetic_is_exact_and_reduced(self):
        half = Rational("1/2")
        third = Rational("1/3")
        self.assertEqual(half + third, Rational("5/6"))
        self.assertEqual(half * third, Rational("1/6"))
        self.assertEqual(third - half, Rational("-1/6"))
        self.assertEqual(half / third, Rational("3/2"))
        self.assertEqual(-half, Rational("-1/2"))

    def test_reverse_operators_mix_with_ints(self):
        self.assertEqual(1 + Rational("1/2"), Rational("3/2"))
        self.assertEqual(2 - Rational("1/2"), Rational("3/2"))
        self.assertEqual(3 * Rational("2/3"), Rational(2))

    def test_ordering_and_equality(self):
        self.assertTrue(Rational("1/3") < Rational("1/2"))
        self.assertTrue(Rational("1/2") <= Rational("1/2") + 0)
        self.assertEqual(hash(Rational("2/4")), hash(Rational("1/2")))

    def test_zero_predicate(self):
        self.assertTrue(Rational("0/5").is_zero())
        self.assertFalse(Rational("1/5").is_zero())


if __name__ == "__main__":
    unittest.main()
