"""Tests for interval bound propagation and rounding math."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from privacy_precheck.bounds import add_bounds, mul_bounds, rounding_addition
from privacy_precheck.model import Ruleset


class TestAddBounds(unittest.TestCase):
    def test_add_sums_value_and_error(self):
        v, e = add_bounds(2.0, 0.01, 1.5, 0.02)
        self.assertAlmostEqual(v, 3.5)
        self.assertAlmostEqual(e, 0.03)

    def test_add_zero_errors(self):
        v, e = add_bounds(0.0, 0.0, 4.0, 0.0)
        self.assertEqual((v, e), (4.0, 0.0))


class TestMulBounds(unittest.TestCase):
    def test_mul_propagation_with_cross_term(self):
        # E_out = E1*V2 + V1*E2 + E1*E2
        v, e = mul_bounds(2.0, 0.001, 3.0, 0.002)
        self.assertAlmostEqual(v, 6.0)
        self.assertAlmostEqual(e, 0.001 * 3 + 2 * 0.002 + 0.001 * 0.002)
        self.assertAlmostEqual(e, 0.007002)

    def test_mul_shared_operand_correlation_bound(self):
        # Same representation feeds both ports (x*x): bound 2*V*E + E^2.
        v, e = mul_bounds(2.0, 0.01, 2.0, 0.01)
        self.assertAlmostEqual(v, 4.0)
        self.assertAlmostEqual(e, 2 * 2 * 0.01 + 0.01 ** 2)
        self.assertAlmostEqual(e, 0.0401)

    def test_mul_exact_values(self):
        v, e = mul_bounds(0.5, 0.0, 0.25, 0.0)
        self.assertEqual(v, 0.125)
        self.assertEqual(e, 0.0)


class TestRounding(unittest.TestCase):
    def test_rounding_at_power_of_two_scale(self):
        # half unit 0.5 at scale 2**16 -> 0.5 / 65536 = 2**-17
        r = rounding_addition(2, 16, 0.5)
        self.assertAlmostEqual(r, 0.5 / 65536)
        self.assertAlmostEqual(r, 2 ** -17)
        self.assertAlmostEqual(r, 7.62939453125e-6)

    def test_rounding_disabled(self):
        self.assertEqual(rounding_addition(2, 10, None), 0.0)
        self.assertEqual(rounding_addition(2, 10, 0.0), 0.0)

    def test_ruleset_scale_helper(self):
        rules = Ruleset(scale_base=2)
        self.assertEqual(rules.scale(10), 1024.0)
        self.assertAlmostEqual(rules.rounding_bound(10, 0.5), 0.5 / 1024)


if __name__ == "__main__":
    unittest.main()
