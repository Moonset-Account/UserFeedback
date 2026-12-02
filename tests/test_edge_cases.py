"""Edge cases: duplicate labels, interleaving, missing markers and tolerances."""

import contextlib
import io
import json
import unittest
from fractions import Fraction

from forensic_review import AxisMap, Point, review_point_sets
from forensic_review.cli import main as cli_main
from forensic_review.review import _best_for_map, verify_report_against_points
from forensic_review.samples import coplanar_sample, offplane_mirror_sample


class DuplicateLabelTests(unittest.TestCase):
    def test_repeated_labels_with_shuffled_interleaved_order(self) -> None:
        # Two labels are repeated in each scan.  B is deliberately stored in a
        # different, interleaved order; positional matching must not be used.
        points_a = (
            Point("D", 0, 0, 0),
            Point("D", 3, 1, 2),
            Point("E", 1, 4, 0),
            Point("E", 5, 2, 3),
        )
        points_b = (
            Point("E", 9, -7, 7),   # A index 3 / label E
            Point("D", 8, -5, 6),   # A index 1 / label D
            Point("E", 11, -3, 4),  # A index 2 / label E
            Point("D", 7, -2, 4),   # A index 0 / label D
        )
        report = review_point_sets(
            points_a,
            points_b,
            scales=(1,),
            tolerances=(0, 0, 0),
            required_matches=4,
        )

        self.assertEqual(verify_report_against_points(report, points_a, points_b), [])
        self.assertEqual(report.direction, "preserved")
        self.assertEqual(report.preserved.matched_count, 4)
        self.assertEqual(report.mirrored.matched_count, 2)

        pairs = {(m.a_index, m.b_index) for m in report.preserved.matches}
        self.assertEqual(pairs, {(0, 3), (1, 1), (2, 2), (3, 0)})
        self.assertEqual(
            report.preserved.transform.axis_map,
            AxisMap((1, 0, 2), (1, -1, 1)),
        )
        self.assertEqual(
            report.preserved.transform.translation,
            (Fraction(7), Fraction(-2), Fraction(4)),
        )

    def test_unequal_repeated_label_groups_still_match_one_to_one(self) -> None:
        points_a = (Point("X", 0, 0, 0), Point("X", 1, 0, 0))
        points_b = (Point("X", 0, 0, 0),)
        report = review_point_sets(
            points_a,
            points_b,
            scales=(1,),
            tolerances=(0, 0, 0),
        )
        self.assertEqual(verify_report_against_points(report, points_a, points_b), [])
        self.assertEqual(report.preserved.matched_count, 1)
        self.assertEqual(report.mirrored.matched_count, 1)
        for result in (report.preserved, report.mirrored):
            self.assertEqual(len({m.a_index for m in result.matches}), 1)
            self.assertEqual(len({m.b_index for m in result.matches}), 1)


class MissingMarkerTests(unittest.TestCase):
    def test_missing_marker_in_first_scan(self) -> None:
        sample = offplane_mirror_sample()
        points_a = tuple(p for p in sample.points_a if p.label != "P3")
        report = review_point_sets(
            points_a,
            sample.points_b,
            scales=sample.scales,
            tolerances=sample.tolerances,
            required_matches=len(points_a),
        )
        self.assertEqual(verify_report_against_points(report, points_a, sample.points_b), [])
        self.assertEqual(report.direction, "mirrored")
        self.assertEqual(report.mirrored.matched_count, 6)
        self.assertEqual(report.preserved.matched_count, 5)
        self.assertEqual({m.label for m in report.mirrored.matches}, {
            "P1", "P2", "P4", "P5", "P6", "P7"
        })

    def test_missing_marker_in_second_scan(self) -> None:
        sample = offplane_mirror_sample()
        points_b = tuple(p for p in sample.points_b if p.label != "P3")
        report = review_point_sets(
            sample.points_a,
            points_b,
            scales=sample.scales,
            tolerances=sample.tolerances,
            required_matches=len(points_b),
        )
        self.assertEqual(verify_report_against_points(report, sample.points_a, points_b), [])
        self.assertEqual(report.direction, "mirrored")
        self.assertEqual(report.mirrored.matched_count, 6)
        self.assertEqual(report.preserved.matched_count, 5)


class ToleranceBoundaryTests(unittest.TestCase):
    def test_exact_tolerance_boundary_is_accepted(self) -> None:
        points_a = (Point("A", 0, 0, 0), Point("B", 10, 0, 0))
        points_b = (Point("A", 1, 0, 0), Point("B", 12, 0, 0))
        tolerance = (Fraction(1), Fraction(0), Fraction(0))
        hypothesis = _best_for_map(
            points_a,
            points_b,
            AxisMap.identity(),
            Fraction(1),
            tolerance,
        )
        self.assertIsNotNone(hypothesis)
        assert hypothesis is not None
        self.assertEqual(len(hypothesis.matches), 2)
        self.assertEqual(max(m.max_axis_error for m in hypothesis.matches), Fraction(1))
        for match in hypothesis.matches:
            self.assertTrue(all(match.absolute_errors[k] <= tolerance[k] for k in range(3)))

    def test_gap_larger_than_two_tolerances_forces_subset(self) -> None:
        points_a = (Point("A", 0, 0, 0), Point("B", 10, 0, 0))
        # Translation centers are 0 and 3; with tolerance 1 their intervals are
        # [-1, 1] and [2, 4], which do not intersect.
        points_b = (Point("A", 0, 0, 0), Point("B", 13, 0, 0))
        hypothesis = _best_for_map(
            points_a,
            points_b,
            AxisMap.identity(),
            Fraction(1),
            (Fraction(1), Fraction(0), Fraction(0)),
        )
        self.assertIsNotNone(hypothesis)
        assert hypothesis is not None
        self.assertEqual(len(hypothesis.matches), 1)
        self.assertEqual(hypothesis.matches[0].label, "A")
        self.assertEqual(hypothesis.matches[0].max_axis_error, 0)


class CoverageAndValidationTests(unittest.TestCase):
    def test_coverage_fraction_and_impossible_required_count(self) -> None:
        sample = coplanar_sample()
        common = dict(
            scales=sample.scales,
            tolerances=sample.tolerances,
        )

        report_five = review_point_sets(
            sample.points_a,
            sample.points_b,
            required_coverage=Fraction(5, 6),
            **common,
        )
        self.assertEqual(report_five.required_matches, 5)
        self.assertEqual(report_five.direction, "undetermined")

        report_full_coverage = review_point_sets(
            sample.points_a,
            sample.points_b,
            required_coverage=1,
            **common,
        )
        self.assertEqual(report_full_coverage.required_matches, 6)
        self.assertEqual(report_full_coverage.direction, "undetermined")

        impossible = review_point_sets(
            sample.points_a,
            sample.points_b,
            required_matches=7,
            **common,
        )
        self.assertEqual(impossible.required_matches, 7)
        self.assertEqual(impossible.direction, "insufficient")

    def test_invalid_arguments(self) -> None:
        point = Point("L", 0, 0, 0)
        with self.assertRaises(ValueError):
            review_point_sets((), (point,))
        with self.assertRaises(ValueError):
            review_point_sets((point,), (point,), tolerances=(1, 0))
        with self.assertRaises(ValueError):
            review_point_sets((point,), (point,), tolerances=(-1, 0, 0))
        with self.assertRaises(ValueError):
            review_point_sets((point,), (point,), scales=(0,))
        with self.assertRaises(TypeError):
            Point("L", 0, 0.5, 0)


class CliJsonTests(unittest.TestCase):
    def test_coplanar_cli_json_exit_zero(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = cli_main(["--sample", "coplanar", "--json"])
        self.assertEqual(exit_code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["sample"], "coplanar-ambiguous")
        self.assertEqual(payload[0]["expected_direction"], "undetermined")
        self.assertEqual(payload[0]["report"]["direction"], "undetermined")
        self.assertEqual(payload[0]["verification_problems"], [])


if __name__ == "__main__":
    unittest.main()
