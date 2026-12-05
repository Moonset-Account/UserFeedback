"""Contradictory evidence vs. unique determination: the key edge case."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_verify import (  # noqa: E402
    DistanceMarker,
    IntervalMarker,
    TemplateProblem,
    analyze,
    check_assignment,
    find_minimal_conflict,
    is_feasible,
)

from _util import brute_force_projection  # noqa: E402


class ContradictionClassificationTests(unittest.TestCase):
    def test_pure_contradiction_is_reported_as_such_without_fake_value(self):
        p = TemplateProblem(
            n=1,
            bounds=((0, 9),),
            markers=(
                IntervalMarker((1,), 0, 2, label="bin-low"),   # x0 in {0,1}
                IntervalMarker((1,), 5, 7, label="bin-high"),  # x0 in {5,6}
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertIsNone(report.sensitive_value_unique)
        self.assertEqual(report.sensitive_values, [])
        self.assertIsNotNone(report.conflict)
        self.assertEqual(set(report.conflict.indices), {0, 1})
        # The report must serialize cleanly.
        data = report.to_dict()
        self.assertEqual(data["status"], "contradictory")
        self.assertEqual(data["sensitive_values"], [])

    def test_mus_has_minimal_unsat_property(self):
        # Three markers where only the last two clash; the first is irrelevant.
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 0), 3, 4, label="pin-x0-3"),
                IntervalMarker((0, 1), 0, 1, label="x1-zero"),   # x1 == 0
                IntervalMarker((0, 1), 2, 3, label="x1-two"),   # x1 == 2
            ),
            sensitive=0,
        )
        conflict = find_minimal_conflict(p)
        self.assertEqual(set(conflict.indices), {1, 2})
        # Core itself is infeasible...
        self.assertFalse(is_feasible(p.rows_for(conflict.indices), p.bounds))
        # ...and removing any core marker restores feasibility.
        for i in conflict.indices:
            reduced = tuple(j for j in conflict.indices if j != i)
            self.assertTrue(
                is_feasible(p.rows_for(reduced), p.bounds),
                msg=f"conflict not minimal: removing marker {i} still UNSAT",
            )

    def test_contradiction_between_two_different_unique_claims(self):
        # The sharp distinction required by the task: the complete evidence
        # has no template (contradictory), while each coherent marker alone
        # uniquely determines the sensitive value -- to DIFFERENT values.
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 0), 1, 2, label="claims-x0=1"),
                IntervalMarker((1, 0), 2, 3, label="claims-x0=2"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertEqual(report.sensitive_values, [])  # no full-template witness

        # Brute-force oracle agrees the full system has zero solutions.
        self.assertEqual(brute_force_projection(p), {})

        # Two minimum-cardinality coherent exposing subsets, one per claim.
        self.assertEqual(report.minimum_subset_cardinality, 1)
        pinned = sorted(s.pinned_value for s in report.exposing_subsets)
        self.assertEqual(pinned, [1, 2])
        indices = {s.indices[0] for s in report.exposing_subsets}
        self.assertEqual(indices, {0, 1})

        # Each subset witness is valid for ITS subset (and bounds), but the
        # library never presents it as a witness of the full input.
        for sub in report.exposing_subsets:
            sub_problem = TemplateProblem(
                n=p.n, bounds=p.bounds,
                markers=tuple(p.markers[i] for i in sub.indices),
                sensitive=p.sensitive,
            )
            check = check_assignment(sub_problem, sub.witness)
            self.assertTrue(check.ok, msg=check.violations)
            self.assertEqual(sub.witness[0], sub.pinned_value)
        # The full problem remains infeasible for both witnesses.
        for sub in report.exposing_subsets:
            self.assertFalse(check_assignment(p, sub.witness).ok)

    def test_contradiction_on_other_dimension_with_unrelated_pinning_marker(self):
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 0), 3, 4, label="pin-x0-3"),
                IntervalMarker((0, 1), 0, 1, label="x1-zero"),
                IntervalMarker((0, 1), 2, 3, label="x1-two"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertEqual(set(report.conflict.indices), {1, 2})
        # Exactly one coherent minimum exposing subset: the unrelated pin.
        self.assertEqual(len(report.exposing_subsets), 1)
        sub = report.minimum_exposing_subset
        self.assertEqual(sub.indices, (0,))
        self.assertEqual(sub.pinned_value, 3)
        self.assertEqual(report.sensitive_value_unique, None)

    def test_empty_and_reversed_intervals_are_contradictions(self):
        for marker in (
            IntervalMarker((1,), 2, 2),   # [2,2) empty
            IntervalMarker((1,), 7, 3),   # [7,3) reversed
            IntervalMarker((0,), 5, 1),   # constant sum 0 outside empty range
        ):
            p = TemplateProblem(n=1, bounds=((0, 9),), markers=(marker,), sensitive=0)
            report = analyze(p)
            self.assertEqual(report.status, "contradictory", msg=marker.summary)
            self.assertIsNotNone(report.conflict)

    def test_bounds_fix_sensitive_but_markers_contradict_elsewhere(self):
        # Sensitive x0 has a singleton bound domain [5,5]; the two markers
        # clash on the OTHER dimension x1.  Full input is contradictory, but
        # the empty marker subset (bounds alone) already determines x0 = 5.
        p = TemplateProblem(
            n=2,
            bounds=((5, 5), (0, 9)),
            markers=(
                IntervalMarker((0, 1), 0, 1, label="x1-zero"),
                IntervalMarker((0, 1), 2, 3, label="x1-two"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertEqual(set(report.conflict.indices), {0, 1})
        self.assertEqual(report.minimum_subset_cardinality, 0)
        self.assertEqual(report.minimum_exposing_subset.indices, ())
        self.assertEqual(report.minimum_exposing_subset.pinned_value, 5)
        self.assertEqual(report.minimum_exposing_subset.witness, (5, 0))
        # No full-template sensitive value is reported.
        self.assertEqual(report.sensitive_values, [])

    def test_distance_marker_contradiction_classified(self):
        p = TemplateProblem(
            n=1,
            bounds=((0, 9),),
            markers=(
                DistanceMarker((0,), (4,), "eq", label="equidistant"),
                DistanceMarker((0,), (4,), "lt", label="closer-A"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertEqual(set(report.conflict.indices), {0, 1})
        # The equality marker alone pins x0=2; the lt marker alone allows 0,1.
        self.assertEqual(
            analyze(TemplateProblem(n=1, bounds=((0, 9),), markers=(p.markers[0],), sensitive=0)).status,
            "unique",
        )
        # Coherent exposing subsets at cardinality 1: only the equality marker.
        self.assertEqual([s.indices for s in report.exposing_subsets], [(0,)])
        self.assertEqual(report.exposing_subsets[0].pinned_value, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
