"""Cross-checks for the optional SciPy continuous LP mode.

These tests are skipped when scipy is not installed; the core exact solver
has no third-party dependency.
"""

import os
import sys
import unittest
from fractions import Fraction

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    import scipy  # noqa: F401
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False

from envelope_plan import InfeasibleError, solve_continuous, solve_integer  # noqa: E402


@unittest.skipUnless(HAS_SCIPY, "scipy not installed")
class TestContinuousLP(unittest.TestCase):
    def test_canonical_instance_matches_analytic_optimum(self):
        distributions = {
            "A": {1: 1},
            "B": {1: Fraction(1, 2), 3: Fraction(1, 2)},
        }
        envelopes = [(2, 1), (4, 5)]
        plan = solve_continuous(distributions, envelopes)
        self.assertTrue(plan.visible_equal(tolerance=1e-8))
        self.assertAlmostEqual(plan.expected_postage, 3.0, places=8)
        self.assertAlmostEqual(plan.visible["A"][2], 0.5, places=8)
        self.assertAlmostEqual(plan.visible["A"][4], 0.5, places=8)
        # B's forced long archive goes to the large envelope; the short one
        # is optimally assigned entirely to the cheap envelope.
        self.assertAlmostEqual(plan.assignments["B"][3][4], 1.0, places=7)
        self.assertAlmostEqual(plan.assignments["B"][1][2], 1.0, places=7)

    def test_thirds_instance(self):
        distributions = {
            "A": {1: 1},
            "B": {1: Fraction(1, 3), 3: Fraction(2, 3)},
        }
        envelopes = [(2, 1), (4, 5)]
        plan = solve_continuous(distributions, envelopes)
        self.assertTrue(plan.visible_equal())
        self.assertAlmostEqual(plan.expected_postage, 11 / 3, places=7)

    def test_interleaved_instance(self):
        distributions = {
            "L": {1: Fraction(1, 2), 2: Fraction(1, 2)},
            "M": {2: Fraction(1, 2), 3: Fraction(1, 2)},
            "H": {3: Fraction(1, 2), 4: Fraction(1, 2)},
        }
        envelopes = [(2, 1), (3, 2), (5, 10)]
        plan = solve_continuous(distributions, envelopes)
        self.assertTrue(plan.visible_equal(tolerance=1e-7))
        self.assertAlmostEqual(plan.expected_postage, 6.0, places=6)
        self.assertAlmostEqual(plan.visible["H"][2], 0.0, places=7)
        self.assertAlmostEqual(plan.visible["H"][3], 0.5, places=6)
        self.assertAlmostEqual(plan.visible["H"][5], 0.5, places=6)

    def test_integer_optimum_never_below_continuous(self):
        # The D-grid plan is a restricted continuous plan, so its optimum
        # cost must be >= the LP optimum (up to solver tolerance).
        cases = [
            ({"A": {1: 1}, "B": {1: 1, 2: 1}}, [(2, 2), (4, 5)], 2),
            (
                {"X": {1: 1, 2: 1}, "Y": {2: 1, 3: 1}},
                [(2, 1), (3, 3), (5, 8)],
                3,
            ),
            (
                {"P": {1: Fraction(1, 4), 3: Fraction(3, 4)},
                 "Q": {1: Fraction(1, 2), 2: Fraction(1, 2)}},
                [(2, 1), (3, 2), (6, 9)],
                4,
            ),
        ]
        for distributions, envelopes, d in cases:
            integer_plan = solve_integer(distributions, envelopes, denominator=d)
            lp_plan = solve_continuous(distributions, envelopes)
            self.assertGreaterEqual(
                float(integer_plan.expected_postage),
                lp_plan.expected_postage - 1e-7,
                msg=(
                    f"integer {integer_plan.expected_postage} below LP "
                    f"{lp_plan.expected_postage} for {distributions}"
                ),
            )
            self.assertTrue(lp_plan.visible_equal())

    def test_unreachable_budget_raises(self):
        distributions = {"A": {1: 1}, "B": {1: Fraction(1, 2), 3: Fraction(1, 2)}}
        envelopes = [(2, 1), (4, 5)]
        with self.assertRaises(InfeasibleError):
            solve_continuous(distributions, envelopes, budget=1.0)

    def test_oversized_length_raises(self):
        with self.assertRaises(InfeasibleError):
            solve_continuous({"A": {10: 1}}, [(2, 1)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
