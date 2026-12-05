"""End-to-end scenarios: multiple bins jointly reconstruct one dimension."""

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
    evaluate_marker_subset,
    marker_holds,
)

from _util import assert_all_witnesses_valid, brute_force_projection  # noqa: E402


class BinReconstructionTests(unittest.TestCase):
    def test_single_bin_can_pin_dimension_with_half_open_boundary(self):
        # [3, 4) over integers contains exactly 3.
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(IntervalMarker((1, 0), 3, 4, label="x0-bin"),),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 3)
        assert_all_witnesses_valid(self, report, p)
        self.assertEqual(report.minimum_subset_cardinality, 1)
        self.assertEqual(report.minimum_exposing_subset.indices, (0,))

    def test_two_bins_together_reconstruct_sensitive_dimension(self):
        # sum-bin [4,6): x0+x1 in {4,5}; diff-bin [1,3): x0-x1 in {1,2}.
        # Integer parity leaves only (3,1) and (3,2): x0 == 3 in both.
        p = TemplateProblem(
            n=3,
            bounds=((0, 9), (0, 9), (0, 9)),
            markers=(
                IntervalMarker((1, 1, 0), 4, 6, label="sum-bin"),
                IntervalMarker((1, -1, 0), 1, 3, label="diff-bin"),
                IntervalMarker((0, 0, 1), 0, 9, label="x2-bin"),
            ),
            sensitive=0,
            name="two-bin reconstruction",
        )
        expected_proj = brute_force_projection(p)
        self.assertEqual(set(expected_proj), {3})

        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual([v.value for v in report.sensitive_values], [3])
        assert_all_witnesses_valid(self, report, p)

        # Neither bin alone exposes x0; the pair does.
        self.assertEqual(evaluate_marker_subset(p, (0,)).state, "multiple")
        self.assertEqual(evaluate_marker_subset(p, (1,)).state, "multiple")
        pair = evaluate_marker_subset(p, (0, 1))
        self.assertEqual(pair.state, "unique")
        self.assertEqual(pair.pinned_value, 3)

        # Minimum subset search must return the pair (marker 2 is irrelevant).
        self.assertEqual(report.minimum_subset_cardinality, 2)
        self.assertEqual(report.minimum_exposing_subset.indices, (0, 1))
        self.assertEqual(report.minimum_exposing_subset.pinned_value, 3)
        # The subset witness satisfies exactly the subset constraints.
        sub = report.minimum_exposing_subset
        self.assertEqual(sub.witness[0], 3)
        self.assertTrue(all(
            marker_holds(p.markers[i], sub.witness) for i in sub.indices
        ))

    def test_three_way_intersection_with_overlapping_weights(self):
        # s1: x0+x1 = 10 (half-open [10,11)); d1: x0-x1 = 2 ([2,3)).
        # Together they imply x0=6, x1=4.  t1 is a consistent redundant bin
        # 2*x0+x1 = 16 ([16,17)) that adds no new restriction on x0.
        p = TemplateProblem(
            n=2,
            bounds=((0, 20), (0, 20)),
            markers=(
                IntervalMarker((1, 1), 10, 11, label="s1"),
                IntervalMarker((1, -1), 2, 3, label="d1"),
                IntervalMarker((2, 1), 16, 17, label="t1"),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 6)
        assert_all_witnesses_valid(self, report, p)
        # s1+d1 already pin; t1 is redundant -> minimum stays size 2.
        self.assertEqual(report.minimum_subset_cardinality, 2)
        self.assertEqual(set(report.minimum_exposing_subset.indices), {0, 1})

    def test_full_evidence_ambiguous_every_value_has_witness(self):
        # No restrictive markers at all: all ten values of x0 feasible.
        p = TemplateProblem(
            n=2,
            bounds=((0, 9), (0, 9)),
            markers=(),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "ambiguous")
        self.assertEqual([v.value for v in report.sensitive_values], list(range(10)))
        self.assertEqual(len(report.sensitive_values), 10)
        assert_all_witnesses_valid(self, report, p)
        self.assertEqual(report.exposing_subsets, [])
        self.assertIsNone(report.minimum_exposing_subset)

    def test_tight_bins_leaving_two_values_privacy_holds(self):
        # x0 in {0,1} via a width-2 half-open bin; sensitive stays ambiguous.
        p = TemplateProblem(
            n=1,
            bounds=((0, 9),),
            markers=(IntervalMarker((1,), 0, 2, label="narrow"),),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "ambiguous")
        self.assertEqual([v.value for v in report.sensitive_values], [0, 1])
        assert_all_witnesses_valid(self, report, p)
        # The single marker does NOT expose; no subset can (only marker is weak).
        self.assertEqual(report.exposing_subsets, [])


class BoundaryAndInterleavingTests(unittest.TestCase):
    def test_exact_endpoint_values_are_distinguished(self):
        # Markers touching endpoints: a included, b excluded, negative sides.
        p = TemplateProblem(
            n=2,
            bounds=((-5, 5), (-5, 5)),
            markers=(
                IntervalMarker((1, 0), -1, 2, label="wide"),   # x0 in {-1,0,1}
                IntervalMarker((1, 0), 1, 2, label="edge"),    # x0 == 1
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 1)
        # The edge marker alone is already the minimum exposing subset.
        self.assertEqual(report.minimum_exposing_subset.indices, (1,))

    def test_distance_and_interval_markers_interleaved(self):
        # Marker order deliberately alternates types.  The distance markers
        # are jointly consistent with the interval intersection and the two
        # interval bins (indices 1,2) are the minimal pair pinning x0 = 3.
        p = TemplateProblem(
            n=3,
            bounds=((0, 9), (0, 9), (0, 9)),
            markers=(
                # d(A=0, B=(10,0,0)) <  =>  20*x0 - 100 < 0  =>  x0 <= 4
                DistanceMarker(
                    (0, 0, 0), (10, 0, 0), "lt", label="dist-left"
                ),
                IntervalMarker((1, 1, 0), 5, 7, label="sum56"),   # x0+x1 in {5,6}
                IntervalMarker((1, -1, 0), 0, 2, label="diff01"),  # x0-x1 in {0,1}
                # d(A=0, B=(0,4,0)) ==  =>  8*x1 - 16 = 0  =>  x1 = 2
                DistanceMarker(
                    (0, 0, 0), (0, 4, 0), "eq", label="eq-y"
                ),
            ),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique", msg=report.notes)
        self.assertEqual(report.sensitive_value_unique, 3)
        assert_all_witnesses_valid(self, report, p)
        w = report.sensitive_values[0].witness
        # Interleaved equality distance marker forces x1 == 2; the witness is
        # (3, 2, free-z) and every raw marker formula must hold.
        self.assertEqual(w[1], 2)
        for i, marker in enumerate(p.markers):
            self.assertTrue(marker_holds(marker, w), msg=f"marker {i} failed on witness {w}")
        # Minimal exposing pair is the two interval markers (indices 1,2).
        self.assertEqual(report.minimum_subset_cardinality, 2)
        self.assertEqual(report.minimum_exposing_subset.indices, (1, 2))
        # No single marker exposes x0.
        for i in range(4):
            self.assertNotEqual(evaluate_marker_subset(p, (i,)).state, "unique")

    def test_ten_dimensions_max_size_runs_and_pins_last_dim(self):
        n = 10
        bounds = tuple((0, 3) for _ in range(n))
        # Pin x9 via combination: x9 + x8 in [2,3) and x9 - x8 in [0,1).
        # sums {2}; diffs {0}: x9=x8=1.
        markers = [
            IntervalMarker(tuple(1 if i in (8, 9) else 0 for i in range(n)), 2, 3, label="sum89"),
            IntervalMarker(tuple(1 if i == 9 else -1 if i == 8 else 0 for i in range(n)), 0, 1, label="diff98"),
        ]
        p = TemplateProblem(n=n, bounds=bounds, markers=tuple(markers), sensitive=9)
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 1)
        self.assertEqual(len(report.sensitive_values[0].witness), 10)
        assert_all_witnesses_valid(self, report, p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
