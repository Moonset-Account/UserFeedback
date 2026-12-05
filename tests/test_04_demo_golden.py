"""Golden values for the built-in synthetic two-plan demo.

The expected curves were derived by hand (see call_eval/scenarios.py module
docstring) and are asserted against BOTH exact engines; the differential
suite additionally cross-checks randomized instances.
"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_eval as ce  # noqa: E402

F = Fraction

EXPECTED_A = {
    0: F(0),
    1: F(1, 10),
    2: F(51, 80),
    3: F(19, 24),
    4: F(19, 24),
    5: F(209, 240),
    6: F(209, 240),
    7: F(209, 240),
    8: F(209, 240),
    9: F(209, 240),
    10: F(209, 240),
}

EXPECTED_B = {
    0: F(0),
    1: F(0),
    2: F(0),
    3: F(19, 80),
    4: F(19, 80),
    5: F(57, 80),
    6: F(19, 24),
    7: F(19, 24),
    8: F(209, 240),
    9: F(209, 240),
    10: F(209, 240),
}


class TestDemoGolden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = ce.demo_spec()
        cls.scn_a = cls.spec.scenario("方案甲-并行早升级")
        cls.scn_b = cls.spec.scenario("方案乙-串行错峰")
        cls.dp_a = ce.evaluate(cls.scn_a, method="dp")
        cls.en_a = ce.evaluate(cls.scn_a, method="enumerate")
        cls.dp_b = ce.evaluate(cls.scn_b, method="dp")
        cls.en_b = ce.evaluate(cls.scn_b, method="enumerate")

    def test_both_engines_agree(self):
        self.assertEqual(self.dp_a.cumulative, self.en_a.cumulative)
        self.assertEqual(self.dp_a.pmf, self.en_a.pmf)
        self.assertEqual(self.dp_b.cumulative, self.en_b.cumulative)
        self.assertEqual(self.dp_b.pmf, self.en_b.pmf)

    def test_plan_a_golden_curve(self):
        for t, expected in EXPECTED_A.items():
            self.assertEqual(
                self.dp_a.cumulative[t], expected,
                f"plan A minute {t}: got {self.dp_a.cumulative[t]} want {expected}",
            )
        self.assertEqual(self.dp_a.no_success_probability, F(31, 240))
        self.assertEqual(sum(self.dp_a.pmf.values(), F(0)), F(1))

    def test_plan_b_golden_curve(self):
        for t, expected in EXPECTED_B.items():
            self.assertEqual(
                self.dp_b.cumulative[t], expected,
                f"plan B minute {t}: got {self.dp_b.cumulative[t]} want {expected}",
            )
        self.assertEqual(self.dp_b.no_success_probability, F(31, 240))
        self.assertEqual(sum(self.dp_b.pmf.values(), F(0)), F(1))

    def test_plan_a_dominates_early_and_ties_at_horizon(self):
        comp = ce.compare_plans(
            self.scn_a.plan, self.scn_b.plan,
            members=self.spec.members,
            delays=self.spec.delays,
            switches=self.spec.switches,
            horizon=self.spec.horizon,
            required_roles=self.spec.required_roles,
        )
        for t in range(1, 11):
            self.assertGreaterEqual(comp.delta[t], F(0), f"A should be >= B at t={t}")
        self.assertEqual(comp.delta[1], F(1, 10))
        self.assertEqual(comp.delta[2], F(51, 80))
        self.assertEqual(comp.delta[8], F(0))
        self.assertEqual(comp.winner_at_horizon(), "tie")
        table = comp.table()
        self.assertIn("By minute 10", table)

    def test_results_are_exact_fractions_and_jsonable(self):
        for res in (self.dp_a, self.dp_b):
            for t, p in res.cumulative.items():
                self.assertIsInstance(p, Fraction)
            payload = res.to_dict()
            self.assertIsInstance(payload["cumulative"]["10"], str)
            import json
            json.dumps(payload, ensure_ascii=False)  # must not raise


if __name__ == "__main__":
    unittest.main(verbosity=2)
