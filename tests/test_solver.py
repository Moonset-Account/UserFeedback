"""Tests for the exact integer-share solver.

Run with:  python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest
from fractions import Fraction

# Make the workspace root importable regardless of discovery cwd mechanics.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from envelope_plan import (  # noqa: E402
    Envelope,
    InfeasibleError,
    InputError,
    baseline_all_largest,
    solve,
    solve_integer,
    verify_plan,
)


def canonical_instance():
    """The budget trade-off worked through in the README.

    Envelopes: cap 2 / postage 1 (fits length 1 only),
                cap 4 / postage 5 (fits everything).
    Class A: always length 1.
    Class B: length 1 with 1/2, length 3 with 1/2.
    D = 2 makes the optimum an exact integer share plan.
    """
    distributions = {
        "A": {1: 1},
        "B": {1: Fraction(1, 2), 3: Fraction(1, 2)},
    }
    envelopes = [(2, 1), (4, 5)]
    return distributions, envelopes


class TestCanonicalTradeOff(unittest.TestCase):
    def test_optimum_exact_values(self):
        distributions, envelopes = canonical_instance()
        plan = solve_integer(distributions, envelopes, denominator=2)

        report = plan.check()
        self.assertTrue(report.ok, msg="; ".join(report.errors))

        # Optimal common visibility: half cheap small envelope, half large.
        expected_visible = {2: Fraction(1, 2), 4: Fraction(1, 2)}
        self.assertEqual(plan.visible["A"], expected_visible)
        self.assertEqual(plan.visible["B"], expected_visible)
        self.assertEqual(plan.expected_postage, Fraction(3))
        self.assertAlmostEqual(plan.expected_postage_float, 3.0)

        # Class B: the long archive is forced into the large envelope; the
        # short archive is optimally all sent through the cheap one.
        self.assertEqual(plan.shares["B"][3], (0, 2))
        self.assertEqual(plan.shares["B"][1], (2, 0))
        # Class A must mirror the same visible split with its single length.
        self.assertEqual(plan.shares["A"][1], (1, 1))

        # The naive "everyone uses the same largest envelope" costs 5.
        self.assertEqual(baseline_all_largest(plan.envelopes), Fraction(5))
        self.assertEqual(plan.report()["saving_vs_all_largest"], "2")

    def test_thirds_with_denominator_three(self):
        distributions = {
            "A": {1: 1},
            "B": {1: Fraction(1, 3), 3: Fraction(2, 3)},
        }
        envelopes = [(2, 1), (4, 5)]
        plan = solve_integer(distributions, envelopes, denominator=3)
        self.assertTrue(plan.check().ok)
        # q* = (1/3 cap2, 2/3 cap4); E = 1/3*1 + 2/3*5 = 11/3.
        self.assertEqual(plan.expected_postage, Fraction(11, 3))
        self.assertEqual(plan.visible["A"][2], Fraction(1, 3))
        self.assertEqual(plan.visible["A"][4], Fraction(2, 3))
        self.assertEqual(plan.shares["B"][1], (3, 0))
        self.assertEqual(plan.shares["B"][3], (0, 3))
        self.assertEqual(plan.shares["A"][1], (1, 2))

    def test_unified_solve_dispatch(self):
        distributions, envelopes = canonical_instance()
        plan = solve(distributions, envelopes, mode="integer", denominator=2)
        self.assertEqual(plan.expected_postage, Fraction(3))
        with self.assertRaises(InputError):
            solve(distributions, envelopes, mode="bogus")


class TestStructuralCases(unittest.TestCase):
    def test_single_class_uses_cheapest_fitting_envelope(self):
        # Integer counts are accepted as weights and normalised.
        distributions = {"Solo": {1: 2, 2: 1, 4: 3}}
        envelopes = [(2, 1), (3, 2), (5, 4)]
        plan = solve_integer(distributions, envelopes, denominator=6)
        self.assertTrue(plan.check().ok)

        self.assertEqual(plan.shares["Solo"][1], (6, 0, 0))
        self.assertEqual(plan.shares["Solo"][2], (6, 0, 0))
        self.assertEqual(plan.shares["Solo"][4], (0, 0, 6))

        # length 1 (2/6) + length 2 (1/6) -> cap2 mass 1/2; length 4 -> cap5.
        self.assertEqual(
            plan.visible["Solo"],
            {2: Fraction(1, 2), 3: Fraction(0), 5: Fraction(1, 2)},
        )
        self.assertEqual(plan.expected_postage, Fraction(5, 2))

    def test_single_envelope_forces_degenerate_distribution(self):
        distributions = {"A": {1: 1}, "B": {2: 1}}
        plan = solve_integer(distributions, [(3, 7)], denominator=4)
        self.assertTrue(plan.check().ok)
        self.assertEqual(plan.capacities, (3,))
        self.assertEqual(plan.shares["A"][1], (4,))
        self.assertEqual(plan.shares["B"][2], (4,))
        self.assertEqual(plan.visible["A"], {3: Fraction(1)})
        self.assertEqual(plan.visible["B"], {3: Fraction(1)})
        self.assertEqual(plan.expected_postage, Fraction(7))

    def test_zero_probability_lengths_are_skipped(self):
        # Length 99/88 have zero mass AND fit no envelope: they must be ignored.
        distributions = {
            "A": {1: 1, 99: 0},
            "B": {2: Fraction(1, 2), 3: Fraction(1, 2), 88: 0.0},
        }
        envelopes = [(3, 2), (5, 9)]
        plan = solve_integer(distributions, envelopes, denominator=2)
        report = plan.check()
        self.assertTrue(report.ok, msg="; ".join(report.errors))
        self.assertEqual(set(plan.shares["A"].keys()), {1})
        self.assertEqual(set(plan.shares["B"].keys()), {2, 3})
        # Every class still presents the same distribution.
        self.assertEqual(plan.visible["A"], plan.visible["B"])

    def test_oversized_positive_length_is_infeasible(self):
        distributions = {"A": {1: 1, 10: 1}}
        envelopes = [(2, 1), (5, 2)]
        with self.assertRaises(InfeasibleError):
            solve_integer(distributions, envelopes, denominator=2)

    def test_duplicate_capacities_merge_to_cheapest_postage(self):
        envelopes = [
            Envelope(capacity=3, postage=5),
            (3, 2),
            {"capacity": 3, "postage": 9},
            (5, 9),
        ]
        plan = solve_integer({"A": {1: 1}}, envelopes, denominator=1)
        self.assertEqual(plan.capacities, (3, 5))
        self.assertEqual([env.postage for env in plan.envelopes],
                         [Fraction(2), Fraction(9)])
        self.assertEqual(plan.merged_duplicate_capacities, 2)
        # D=1 is deterministic: length 1 takes the cheapest fitting option.
        self.assertEqual(plan.shares["A"][1], (1, 0))
        self.assertEqual(plan.expected_postage, Fraction(2))

    def test_budget_filters_plans(self):
        distributions, envelopes = canonical_instance()
        plan = solve_integer(distributions, envelopes, denominator=2, budget=3)
        self.assertEqual(plan.expected_postage, Fraction(3))

        plan_loose = solve_integer(
            distributions, envelopes, denominator=2, budget="10"
        )
        self.assertEqual(plan_loose.expected_postage, Fraction(3))

        with self.assertRaises(InfeasibleError):
            solve_integer(distributions, envelopes, denominator=2,
                          budget=Fraction(5, 2))

    def test_deterministic_repeated_runs(self):
        distributions, envelopes = canonical_instance()
        first = solve_integer(distributions, envelopes, denominator=4)
        second = solve_integer(distributions, envelopes, denominator=4)
        self.assertEqual(first.expected_postage, second.expected_postage)
        self.assertEqual(first.shares, second.shares)
        self.assertEqual(first.visible, second.visible)


class TestInterleavedSupports(unittest.TestCase):
    """Staggered length/capacity boundaries with three coupled classes.

    Capacities 2/3/5 with prices 1/2/10:
      length 1,2 fit all three; length 3 fits {3,5}; length 4 fits only 5.
    Classes:
      L: lengths 1,2 each 1/2        (can use the cheap cap-2 envelope)
      M: lengths 2,3 each 1/2        (length 2 reaches cap-2; length 3 not)
      H: lengths 3,4 each 1/2        (length 4 is forced into cap-5)
    The common distribution is forced to q(cap2)=0 and q(cap3) <= 1/2;
    the optimum is q = (0, 1/2, 1/2) with expected postage 6, versus the
    all-largest baseline of 10.
    """

    DISTRIBUTIONS = {
        "L": {1: Fraction(1, 2), 2: Fraction(1, 2)},
        "M": {2: Fraction(1, 2), 3: Fraction(1, 2)},
        "H": {3: Fraction(1, 2), 4: Fraction(1, 2)},
    }
    ENVELOPES = [(2, 1), (3, 2), (5, 10)]

    def test_interleaved_optimum(self):
        plan = solve_integer(self.DISTRIBUTIONS, self.ENVELOPES, denominator=2)
        report = plan.check()
        self.assertTrue(report.ok, msg="; ".join(report.errors))

        expected_q = {2: Fraction(0), 3: Fraction(1, 2), 5: Fraction(1, 2)}
        for cid in ("L", "M", "H"):
            self.assertEqual(plan.visible[cid], expected_q, msg=cid)
        self.assertEqual(plan.expected_postage, Fraction(6))
        self.assertEqual(baseline_all_largest(plan.envelopes), Fraction(10))

        # Class H's boundary constraints are visible in its share rows.
        self.assertEqual(plan.shares["H"][4], (0, 0, 2))  # only cap 5
        self.assertEqual(plan.shares["H"][3], (0, 2, 0))  # optimally all cap 3

        # Every class's stored probabilities equal shares / D.
        for cid in plan.class_ids:
            for length, n_tuple in plan.shares[cid].items():
                self.assertEqual(
                    plan.probabilities[cid][length],
                    tuple(Fraction(n, 2) for n in n_tuple),
                )

    def test_report_is_json_safe(self):
        plan = solve_integer(self.DISTRIBUTIONS, self.ENVELOPES, denominator=2)
        text = json.dumps(plan.report(), ensure_ascii=False)
        self.assertIn("6", text)
        parsed = json.loads(text)
        self.assertEqual(parsed["expected_postage"], "6")
        self.assertEqual(set(parsed["classes"].keys()), {"L", "M", "H"})


class TestVerification(unittest.TestCase):
    def test_verify_accepts_valid_plan(self):
        distributions, envelopes = canonical_instance()
        plan = solve_integer(distributions, envelopes, denominator=2)
        report = verify_plan(plan)
        self.assertTrue(report.ok, report.errors)

    def test_verify_detects_tampered_shares(self):
        distributions, envelopes = canonical_instance()
        plan = solve_integer(distributions, envelopes, denominator=2)
        # Rewrite A's single row so A presents (1, 0) while the stored visible
        # distribution still claims (1/2, 1/2).
        plan.shares["A"][1] = (2, 0)
        report = verify_plan(plan)
        self.assertFalse(report.ok)
        joined = " | ".join(report.errors)
        self.assertTrue(
            "visible" in joined or "differ" in joined or "recomputed" in joined,
            msg=joined,
        )

    def test_verify_detects_bad_postage_claim(self):
        distributions, envelopes = canonical_instance()
        plan = solve_integer(distributions, envelopes, denominator=2)
        plan.expected_postage = Fraction(99)
        report = verify_plan(plan)
        self.assertFalse(report.ok)
        self.assertTrue(any("expected postage" in e for e in report.errors))


class TestInputValidation(unittest.TestCase):
    def test_empty_distributions(self):
        with self.assertRaises(InputError):
            solve_integer({}, [(2, 1)], denominator=2)

    def test_empty_envelopes(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1: 1}}, [], denominator=2)

    def test_bad_envelope_spec(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1: 1}}, [42], denominator=2)

    def test_negative_weight(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1: Fraction(-1, 2)}}, [(2, 1)], denominator=2)

    def test_non_integer_length(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1.5: 1}}, [(2, 1)], denominator=2)

    def test_bad_denominator(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1: 1}}, [(2, 1)], denominator=0)
        with self.assertRaises(InputError):
            solve_integer({"A": {1: 1}}, [(2, 1)], denominator=1.5)

    def test_unknown_envelope_mapping_keys(self):
        with self.assertRaises(InputError):
            solve_integer({"A": {1: 1}}, [{"foo": 1, "bar": 2}], denominator=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
