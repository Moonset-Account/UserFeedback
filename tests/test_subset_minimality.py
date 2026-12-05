"""Correctness and minimality of the minimum exposing-subset search."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_verify import (  # noqa: E402
    IntervalMarker,
    TemplateProblem,
    analyze,
    check_assignment,
    evaluate_marker_subset,
    find_minimum_exposing_subsets,
)

from _util import brute_force_exposing_subsets, random_problem  # noqa: E402


class SubsetSearchPropertyTests(unittest.TestCase):
    def test_returned_minimum_matches_exhaustive_enumeration(self):
        rng = random.Random(99173)
        for case in range(40):
            n = rng.randint(1, 4)
            width = rng.randint(1, 4)
            m = rng.randint(0, 6)
            problem = random_problem(rng, n=n, width=width, m=m)

            exhaustive = brute_force_exposing_subsets(problem)
            reports, card, truncated = find_minimum_exposing_subsets(problem)
            self.assertFalse(truncated)

            if not exhaustive:
                self.assertEqual(reports, [], msg=f"case {case}: expected no exposing subset")
                self.assertIsNone(card)
                continue

            min_card = min(len(combo) for combo, _v, _w in exhaustive)
            self.assertEqual(card, min_card, msg=f"case {case} cardinality mismatch")
            brute_min_combos = {
                combo for combo, _v, _w in exhaustive if len(combo) == min_card
            }
            got_combos = {rep.indices for rep in reports}
            # Our search returns *all* minimum combos (within cap); with m<=6
            # the cap is far above the total possible count.
            self.assertEqual(got_combos, brute_min_combos, msg=f"case {case} combo mismatch")

            # Every returned report is a genuine exposing subset with a
            # valid witness and the pinned value agrees with the brute oracle.
            brute_lookup = {combo: (v, w) for combo, v, w in exhaustive}
            for rep in reports:
                verdict = evaluate_marker_subset(problem, rep.indices)
                self.assertEqual(verdict.state, "unique")
                self.assertEqual(rep.pinned_value, brute_lookup[rep.indices][0])
                sub_problem = TemplateProblem(
                    n=problem.n,
                    bounds=problem.bounds,
                    markers=tuple(problem.markers[i] for i in rep.indices),
                    sensitive=problem.sensitive,
                )
                check = check_assignment(sub_problem, rep.witness)
                self.assertTrue(check.ok, msg=check.violations)
                self.assertEqual(rep.witness[problem.sensitive], rep.pinned_value)

    def test_minimum_subset_is_inclusion_minimal(self):
        # Headline instance with a redundant third marker.
        p = TemplateProblem(
            n=3,
            bounds=((0, 9), (0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 1, 0), 4, 6, label="sum"),
                IntervalMarker((1, -1, 0), 1, 3, label="diff"),
                IntervalMarker((2, 2, 0), 8, 20, label="double-sum"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        sub = report.minimum_exposing_subset
        self.assertEqual(sub.indices, (0, 1))
        # Removing any member of a minimum-cardinality subset must destroy
        # unique exposure (each one-marker subset is multiple).
        for i in sub.indices:
            reduced = tuple(j for j in sub.indices if j != i)
            self.assertNotEqual(evaluate_marker_subset(p, reduced).state, "unique")

    def test_empty_subset_when_bounds_already_fix_sensitive_dimension(self):
        p = TemplateProblem(
            n=3,
            bounds=((4, 4), (0, 9), (0, 9)),
            markers=(
                IntervalMarker((0, 1, 0), 0, 10, label="loose-y"),
                IntervalMarker((0, 0, 1), 0, 10, label="loose-z"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 4)
        self.assertEqual(report.minimum_subset_cardinality, 0)
        self.assertEqual(report.minimum_exposing_subset.indices, ())
        self.assertEqual(report.minimum_exposing_subset.pinned_value, 4)
        self.assertEqual(report.minimum_exposing_subset.witness, (4, 0, 0))

    def test_empty_marker_list_with_non_singleton_domain_has_no_subset(self):
        p = TemplateProblem(n=2, bounds=((0, 5), (0, 5)), markers=(), sensitive=0)
        reports, card, _ = find_minimum_exposing_subsets(p)
        self.assertEqual(reports, [])
        self.assertIsNone(card)
        report = analyze(p)
        self.assertEqual(report.status, "ambiguous")

    def test_all_minimum_subsets_reported_when_several_alternatives(self):
        # Two independent markers each pin x0 to the same value 3; plus a
        # third weak marker.  Both singleton subsets are minimum exposures.
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 0), 3, 4, label="pin-a"),
                IntervalMarker((1, 0), 3, 4, label="pin-b"),
                IntervalMarker((0, 1), 0, 9, label="y-range"),
            ),
            sensitive=0,
        )
        reports, card, truncated = find_minimum_exposing_subsets(p)
        self.assertEqual(card, 1)
        self.assertFalse(truncated)
        self.assertEqual({r.indices for r in reports}, {(0,), (1,)})
        self.assertTrue(all(r.pinned_value == 3 for r in reports))

    def test_unsat_subset_never_counts_as_exposing(self):
        # Two pinning markers that clash with each other: the PAIR has no
        # model and must never be returned as an exposing subset (vacuous
        # truth).  Each singleton is itself a consistent exposure to a
        # different value, so the search returns the singleton reports only.
        p = TemplateProblem(
            n=1,
            bounds=((0, 9),),
            markers=(
                IntervalMarker((1,), 1, 2, label="claim-1"),  # [1,2) -> x0 = 1
                IntervalMarker((1,), 2, 3, label="claim-2"),  # [2,3) -> x0 = 2
            ),
            sensitive=0,
        )
        verdict_pair = evaluate_marker_subset(p, (0, 1))
        self.assertEqual(verdict_pair.state, "unsat")
        reports, card, _ = find_minimum_exposing_subsets(p)
        self.assertEqual(card, 1)
        self.assertEqual({r.indices for r in reports}, {(0,), (1,)})
        self.assertTrue(all(len(r.indices) == 1 for r in reports))
        self.assertNotIn((0, 1), {r.indices for r in reports})

        # A clash between two WIDE bins that each leave two sensitive values
        # has no consistent exposing subset at any cardinality.
        weak = TemplateProblem(
            n=1,
            bounds=((0, 9),),
            markers=(
                IntervalMarker((1,), 0, 2, label="low"),   # x0 in {0,1}
                IntervalMarker((1,), 5, 7, label="high"),  # x0 in {5,6}
            ),
            sensitive=0,
        )
        self.assertEqual(evaluate_marker_subset(weak, (0, 1)).state, "unsat")
        weak_reports, weak_card, _ = find_minimum_exposing_subsets(weak)
        self.assertEqual(weak_reports, [])
        self.assertIsNone(weak_card)


if __name__ == "__main__":
    unittest.main(verbosity=2)
