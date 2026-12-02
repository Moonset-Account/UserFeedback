"""Tests for the required coplanar and off-plane synthetic samples."""

import json
import unittest

from forensic_review.review import verify_report_against_points
from forensic_review.samples import (
    MIRROR_TRANSFORM,
    PLANAR_PRESERVED_EQUIVALENT,
    coplanar_sample,
    offplane_mirror_sample,
    offplane_preserved_sample,
)


class CoplanarSampleTests(unittest.TestCase):
    def test_coplanar_points_make_handedness_undetermined(self) -> None:
        sample = coplanar_sample()
        report = sample.review()
        problems = verify_report_against_points(report, sample.points_a, sample.points_b)

        self.assertEqual(problems, [])
        self.assertEqual(report.direction, "undetermined")
        self.assertTrue(report.undetermined)
        self.assertEqual(report.required_matches, 6)
        self.assertEqual(report.preserved.matched_count, 6)
        self.assertEqual(report.mirrored.matched_count, 6)

        for result in (report.preserved, report.mirrored):
            self.assertEqual(len(result.matches), 6)
            self.assertEqual(len({m.a_index for m in result.matches}), 6)
            self.assertEqual(len({m.b_index for m in result.matches}), 6)
            self.assertEqual(
                {m.label for m in result.matches},
                {f"P{i}" for i in range(1, 7)},
            )
            self.assertEqual(result.transform.chirality, result.chirality)
            # The polished translation recovers the exact rational construction.
            self.assertEqual(result.total_absolute_error, 0)

        self.assertEqual(report.preserved.transform, PLANAR_PRESERVED_EQUIVALENT)
        self.assertEqual(report.mirrored.transform, MIRROR_TRANSFORM)

        # The report is JSON-serializable and contains recomputable rational data.
        encoded = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn('"direction": "undetermined"', encoded)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["preserved"]["transform"]["scale"], "3/2")
        self.assertEqual(decoded["mirrored"]["transform"]["translation"], ["10", "20", "7"])


class OffPlaneMirrorSampleTests(unittest.TestCase):
    def test_extra_offplane_marker_distinguishes_mirror(self) -> None:
        sample = offplane_mirror_sample()
        report = sample.review()
        problems = verify_report_against_points(report, sample.points_a, sample.points_b)

        self.assertEqual(problems, [])
        self.assertEqual(report.direction, "mirrored")
        self.assertEqual(report.required_matches, 7)
        self.assertEqual(report.mirrored.matched_count, 7)
        self.assertEqual(report.preserved.matched_count, 6)
        self.assertEqual(report.mirrored.transform, MIRROR_TRANSFORM)

        mirror_labels = {m.label for m in report.mirrored.matches}
        self.assertEqual(mirror_labels, {f"P{i}" for i in range(1, 8)})

        # The determinant +1 class explains exactly the six planar landmarks.
        preserved_labels = {m.label for m in report.preserved.matches}
        self.assertEqual(preserved_labels, {f"P{i}" for i in range(1, 7)})
        self.assertEqual(report.preserved.transform, PLANAR_PRESERVED_EQUIVALENT)

        # Recompute the decisive P7 separation from the reported transforms.
        p7_a = next(p for p in sample.points_a if p.label == "P7")
        p7_b = next(p for p in sample.points_b if p.label == "P7")
        mirror_errors = report.mirrored.transform.absolute_residuals(p7_a, p7_b)
        preserved_errors = report.preserved.transform.absolute_residuals(p7_a, p7_b)
        self.assertEqual(max(mirror_errors), 0)
        self.assertEqual(preserved_errors[2], 6)
        self.assertGreater(preserved_errors[2], max(sample.tolerances))


class OffPlanePreservedSampleTests(unittest.TestCase):
    def test_symmetric_fixture_distinguishes_preserved(self) -> None:
        sample = offplane_preserved_sample()
        report = sample.review()
        problems = verify_report_against_points(report, sample.points_a, sample.points_b)

        self.assertEqual(problems, [])
        self.assertEqual(report.direction, "preserved")
        self.assertEqual(report.preserved.matched_count, 7)
        self.assertEqual(report.mirrored.matched_count, 6)
        self.assertEqual(report.preserved.transform, PLANAR_PRESERVED_EQUIVALENT)

        p7_a = next(p for p in sample.points_a if p.label == "P7")
        p7_b = next(p for p in sample.points_b if p.label == "P7")
        self.assertEqual(
            max(report.preserved.transform.absolute_residuals(p7_a, p7_b)),
            0,
        )
        mirror_p7_error_z = report.mirrored.transform.absolute_residuals(p7_a, p7_b)[2]
        self.assertEqual(mirror_p7_error_z, 6)


if __name__ == "__main__":
    unittest.main()
