import helpers  # noqa: F401  (sys.path bootstrap for python -I)
import unittest

from helpers import INF, NEG_INF


class InfinityTests(unittest.TestCase):
    def test_ordering_against_integers(self):
        self.assertLess(NEG_INF, -10**100)
        self.assertLess(-(10**100), INF)
        self.assertGreater(10**100, NEG_INF)
        self.assertGreater(INF, 10**100)
        self.assertLess(NEG_INF, INF)
        self.assertEqual(INF, INF)
        self.assertEqual(NEG_INF, NEG_INF)
        self.assertNotEqual(INF, NEG_INF)
        self.assertEqual(sorted([INF, 3, NEG_INF, 0]), [NEG_INF, 0, 3, INF])

    def test_min_max_clamps(self):
        self.assertEqual(max(NEG_INF, 5), 5)
        self.assertEqual(min(INF, 5), 5)
        self.assertEqual(max(NEG_INF, NEG_INF), NEG_INF)
        self.assertEqual(min(INF, INF), INF)

    def test_arithmetic(self):
        self.assertEqual(INF + 7, INF)
        self.assertEqual(NEG_INF - 7, NEG_INF)
        self.assertEqual(3 + NEG_INF, NEG_INF)
        self.assertEqual(-INF, NEG_INF)
        self.assertEqual(-NEG_INF, INF)
        self.assertEqual(abs(NEG_INF), INF)
        self.assertEqual(2 * INF, INF)
        self.assertEqual(-3 * INF, NEG_INF)
        self.assertEqual(5 - INF, NEG_INF)
        self.assertEqual(5 - NEG_INF, INF)

    def test_undefined_arithmetic_raises(self):
        with self.assertRaises(OverflowError):
            _ = INF + NEG_INF
        with self.assertRaises(OverflowError):
            _ = INF - INF
        with self.assertRaises(OverflowError):
            _ = 0 * INF

    def test_no_float_involved(self):
        # Wide integers keep exact ordering; no float coercion happens.
        huge = 10**300
        self.assertLess(huge, INF)
        self.assertGreater(-huge, NEG_INF)


if __name__ == "__main__":
    unittest.main()
