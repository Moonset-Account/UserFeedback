"""Tests for exact rational intervals and interval arithmetic."""

import unittest
from fractions import Fraction

from expr_eval import Interval, add_intervals, min_intervals, to_fraction


class TestInterval(unittest.TestCase):
    def test_exact_rational_coercion(self):
        self.assertEqual(to_fraction("1/3"), Fraction(1, 3))
        self.assertEqual(to_fraction(2), Fraction(2))
        self.assertEqual(to_fraction(Fraction(3, 7)), Fraction(3, 7))
        self.assertEqual(Interval("1/3", "2/3").width, Fraction(1, 3))

    def test_float_endpoints_rejected(self):
        with self.assertRaises(TypeError):
            Interval(0.1, 0.2)

    def test_inverted_interval_rejected(self):
        with self.assertRaises(ValueError):
            Interval(2, 1)

    def test_point_interval(self):
        point = Interval.point("5/2")
        self.assertEqual((point.lo, point.hi), (Fraction(5, 2), Fraction(5, 2)))
        self.assertTrue(point.contains("5/2"))
        self.assertFalse(point.contains(3))

    def test_coerce_pair_and_mapping(self):
        self.assertEqual(Interval.coerce((1, 2)), Interval(1, 2))
        self.assertEqual(Interval.coerce({"lo": "1/2", "hi": 3}), Interval("1/2", 3))
        self.assertEqual(Interval.coerce(Interval(0, 1)), Interval(0, 1))
        with self.assertRaises(TypeError):
            Interval.coerce("nope")

    def test_add_intervals_exact(self):
        result = add_intervals(Interval("1/3", "2/3"), Interval("1/6", "1/2"))
        self.assertEqual(result, Interval("1/2", Fraction(7, 6)))

    def test_min_intervals_formula(self):
        # min over [1,4] and [3,8] has range [min(1,3)=1, min(4,8)=4]
        self.assertEqual(min_intervals(Interval(1, 4), Interval(3, 8)), Interval(1, 4))
        # overlapping / crossed endpoints
        self.assertEqual(min_intervals(Interval(3, 8), Interval(1, 4)), Interval(1, 4))
        # disjoint intervals: min range is the lower interval entirely
        self.assertEqual(min_intervals(Interval(5, 6), Interval(1, 2)), Interval(1, 2))
        # degenerate
        self.assertEqual(min_intervals(Interval(2, 2), Interval(1, 5)), Interval(1, 2))


if __name__ == "__main__":
    unittest.main()
