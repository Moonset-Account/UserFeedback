import unittest

import helpers  # noqa: F401  (sys.path bootstrap for python -I)
from balance import INF, NEG_INF, IntegerInterval
from balance.interval import EMPTY_INTERVAL


class IntegerIntervalTests(unittest.TestCase):
    def test_finite_interval_membership_and_iteration(self):
        iv = IntegerInterval(-2, 3)
        self.assertTrue(iv.bounded)
        self.assertEqual(len(iv), 6)
        self.assertEqual(list(iv), [-2, -1, 0, 1, 2, 3])
        self.assertIn(0, iv)
        self.assertNotIn(-3, iv)
        self.assertNotIn(4, iv)

    def test_unbounded_tails(self):
        tail_hi = IntegerInterval(4, INF)
        tail_lo = IntegerInterval(NEG_INF, -9)
        whole = IntegerInterval(NEG_INF, INF)
        self.assertTrue(tail_hi.is_tail and tail_lo.is_tail and whole.is_tail)
        self.assertIn(10**50, tail_hi)
        self.assertNotIn(3, tail_hi)
        self.assertIn(-(10**50), tail_lo)
        self.assertIn(0, whole)
        for iv in (tail_hi, tail_lo, whole):
            with self.assertRaises(OverflowError):
                len(iv)
            with self.assertRaises(OverflowError):
                list(iv)

    def test_inverted_interval_rejected(self):
        with self.assertRaises(ValueError):
            IntegerInterval(5, 4)
        with self.assertRaises(TypeError):
            IntegerInterval(1.0, 2)

    def test_empty_sentinel(self):
        self.assertFalse(EMPTY_INTERVAL)
        self.assertEqual(len(EMPTY_INTERVAL), 0)
        self.assertEqual(list(EMPTY_INTERVAL), [])
        self.assertNotIn(0, EMPTY_INTERVAL)

    def test_equality_and_repr(self):
        self.assertEqual(IntegerInterval(1, INF), IntegerInterval(1, INF))
        self.assertNotEqual(IntegerInterval(1, INF), IntegerInterval(2, INF))
        self.assertIn("INF", repr(IntegerInterval(1, INF)))


if __name__ == "__main__":
    unittest.main()
