"""Tests for matrix gear shifts and fractional sample-grid boundaries."""

import unittest
from fractions import Fraction

from mixing_authorization import authorize
from mixing_authorization.model import MixSegment


class TimelineBoundaryTests(unittest.TestCase):
    def test_fractional_boundary_checks_both_adjacent_samples_and_both_matrices(self):
        segments = [
            MixSegment(
                id="old_gear",
                matrix=((1, 0), (0, 1)),
                start=0,
                end=Fraction(7, 3),  # 2.333..., between sample indices 2 and 3
            ),
            MixSegment(
                id="new_gear",
                matrix=((2, 0), (0, 2)),  # rows are scaled; rational coefficients compensate
                start=Fraction(7, 3),
                end=10,
            ),
        ]
        report = authorize(
            requests=[{"id": "crossing_subtraction", "combination": (1, -1)}],
            allowed=((1, 0), (0, 1)),
            segments=segments,
            sample_count=5,  # samples 0..4; adjacent boundary samples are 2 and 3
        )

        verdict = report.verdict("crossing_subtraction")
        self.assertTrue(verdict.publishable)
        self.assertEqual(
            dict(verdict.coefficients_by_segment),
            {
                "old_gear": (Fraction(1), Fraction(-1)),
                "new_gear": (Fraction(1, 2), Fraction(-1, 2)),
            },
        )

        self.assertEqual(len(verdict.boundary_gates), 1)
        gate = verdict.boundary_gates[0]
        self.assertEqual(gate.position, Fraction(7, 3))
        self.assertEqual(gate.kind, "between_sample_cells")
        self.assertEqual(gate.sample_indices, (2, 3))
        self.assertEqual(gate.left_segment_id, "old_gear")
        self.assertEqual(gate.right_segment_id, "new_gear")
        self.assertTrue(gate.passed)
        self.assertTrue(all((gate.left_recoverable, gate.right_recoverable,
                              gate.left_permitted, gate.right_permitted)))

        # Coverage auditing sees all integer samples assigned to exactly one side.
        self.assertEqual(report.structural_issues, ())
        self.assertEqual(report.sample_indices, (0, 1, 2, 3, 4))

    def test_fractional_boundary_fails_when_one_side_cannot_generate(self):
        segments = [
            MixSegment(id="old_gear", matrix=((1, 0), (0, 1)), start=0, end=Fraction(5, 2)),
            MixSegment(id="new_gear", matrix=((1, 0),), start=Fraction(5, 2), end=10),
        ]
        report = authorize(
            requests=[
                {"id": "solo_b", "combination": (0, 1)},
                {"id": "solo_a", "combination": (1, 0)},
            ],
            allowed=((1, 0), (0, 1)),
            segments=segments,
            sample_count=6,
        )

        solo_b = report.verdict("solo_b")
        self.assertFalse(solo_b.publishable)
        self.assertFalse(solo_b.exact_recoverable)

        gate = solo_b.boundary_gates[0]
        self.assertEqual(gate.position, Fraction(5, 2))
        self.assertEqual(gate.sample_indices, (2, 3))
        self.assertTrue(gate.left_recoverable)
        self.assertFalse(gate.right_recoverable)
        self.assertTrue(gate.left_permitted and gate.right_permitted)
        self.assertFalse(gate.passed)
        self.assertTrue(any("sample_indices" in reason or "cross-boundary" in reason
                             for reason in solo_b.reasons))

        # The exact linear basis for the new one-row matrix is the missing e1 direction.
        self.assertEqual(len(solo_b.recovery_evidence), 1)
        evidence = solo_b.recovery_evidence[0]
        self.assertEqual(evidence.space_id, "device-rows:new_gear")
        self.assertEqual(evidence.basis, ((Fraction(0), Fraction(1)),))
        self.assertEqual(evidence.witness, (Fraction(0), Fraction(1)))
        self.assertEqual(evidence.pairing, Fraction(1))

        # The vector present in both row spaces remains publishable.
        solo_a = report.verdict("solo_a")
        self.assertTrue(solo_a.publishable)
        self.assertEqual(
            dict(solo_a.coefficients_by_segment),
            {"old_gear": (1, 0), "new_gear": (1,)},
        )

    def test_explicit_string_boundary_and_grid_only_policy(self):
        segments = [
            MixSegment(id="a", matrix=((1, 0), (0, 1)), start=0, end="3/2"),
            MixSegment(id="b", matrix=((1, 0), (0, 1)), start="3/2", end=8),
        ]
        report = authorize(
            requests=[{"id": "q", "combination": (0, 1)}],
            allowed=((0, 1),),
            segments=segments,
            boundaries=["3/2"],
            sample_count=4,
            cross_boundary_policy="grid_only",
        )
        verdict = report.verdict("q")
        self.assertEqual(verdict.boundary_gates, ())
        self.assertTrue(verdict.publishable)

    def test_aligned_integer_boundary_uses_normal_grid_assignment(self):
        segments = [
            MixSegment(id="old", matrix=((1, 0), (0, 1)), start=0, end=2),
            MixSegment(id="new", matrix=((1, 0), (0, 1)), start=2, end=6),
        ]
        report = authorize(
            requests=[{"id": "q", "combination": (1, 0)}],
            allowed=((1, 0),),
            segments=segments,
            sample_count=4,
        )
        verdict = report.verdict("q")
        # Default policy only adds the special dual gate for non-integer boundaries.
        self.assertEqual(verdict.boundary_gates, ())
        self.assertTrue(verdict.publishable)
        self.assertEqual(report.structural_issues, ())

    def test_multiple_interleaved_switches_keep_each_boundary_gate(self):
        segments = [
            MixSegment(id="gear_a", matrix=((1, 0), (0, 1)), start=0, end=Fraction(3, 2)),
            MixSegment(id="gear_b", matrix=((2, 0), (0, 2)), start=Fraction(3, 2), end=Fraction(7, 2)),
            MixSegment(id="gear_a_return", matrix=((1, 0), (0, 1)), start=Fraction(7, 2), end=8),
        ]
        report = authorize(
            requests=[{"id": "interleaved_voice", "combination": (1, -1)}],
            allowed=((1, 0), (0, 1)),
            segments=segments,
            sample_count=8,
        )
        verdict = report.verdict("interleaved_voice")

        self.assertTrue(verdict.publishable)
        self.assertEqual(report.sample_indices, tuple(range(8)))
        self.assertEqual(
            [gate.position for gate in verdict.boundary_gates],
            [Fraction(3, 2), Fraction(7, 2)],
        )
        self.assertEqual(
            [gate.sample_indices for gate in verdict.boundary_gates],
            [(1, 2), (3, 4)],
        )
        self.assertEqual(
            [gate.left_segment_id for gate in verdict.boundary_gates],
            ["gear_a", "gear_b"],
        )
        self.assertEqual(
            [gate.right_segment_id for gate in verdict.boundary_gates],
            ["gear_b", "gear_a_return"],
        )
        self.assertTrue(all(gate.passed for gate in verdict.boundary_gates))
        self.assertEqual(
            dict(verdict.coefficients_by_segment),
            {
                "gear_a": (Fraction(1), Fraction(-1)),
                "gear_b": (Fraction(1, 2), Fraction(-1, 2)),
                "gear_a_return": (Fraction(1), Fraction(-1)),
            },
        )
        self.assertEqual(report.structural_issues, ())

    def test_segment_specific_permission_is_checked_per_period(self):
        identity = ((1, 0), (0, 1))
        segments = [
            MixSegment(
                id="open_period",
                matrix=identity,
                start=0,
                end=2,
                allowed=((1, 0), (0, 1)),
            ),
            MixSegment(
                id="strict_period",
                matrix=identity,
                start=2,
                end=4,
                allowed=((1, -1),),
            ),
        ]
        report = authorize(
            requests=[
                {"id": "subtraction", "combination": (1, -1)},
                {"id": "solo_a", "combination": (1, 0)},
            ],
            allowed=((1, 0), (0, 1)),
            segments=segments,
            sample_count=4,
        )

        subtraction = report.verdict("subtraction")
        solo_a = report.verdict("solo_a")
        self.assertTrue(subtraction.publishable)
        self.assertTrue(solo_a.exact_recoverable)
        self.assertFalse(solo_a.authorized)
        self.assertFalse(solo_a.publishable)

        segment_safety = dict(report.segment_remix_safety)
        self.assertEqual(segment_safety["open_period"].channel_ids, ("subtraction", "solo_a"))
        self.assertEqual(segment_safety["strict_period"].channel_ids, ("subtraction",))
        self.assertTrue(all(safety.safe for safety in segment_safety.values()))
        self.assertTrue(report.compliant)
        self.assertIn("segment_remix_safety", report.to_data())

    def test_active_segment_ids_restrict_where_request_is_required(self):
        segments = [
            MixSegment(id="first", matrix=((1, 0), (0, 1)), start=0, end=Fraction(3, 2)),
            MixSegment(id="second", matrix=((1, 0),), start=Fraction(3, 2), end=4),
        ]
        report = authorize(
            requests=[
                {
                    "id": "only_first_period",
                    "combination": (0, 1),
                    "active_segment_ids": ["first"],
                }
            ],
            allowed=((1, 0), (0, 1)),
            segments=segments,
            sample_count=4,
        )
        verdict = report.verdict("only_first_period")
        self.assertTrue(verdict.publishable)
        self.assertEqual([segment_id for segment_id, _ in verdict.coefficients_by_segment], ["first"])
        self.assertEqual(verdict.boundary_gates, ())
        self.assertEqual(len(verdict.segment_verdicts), 1)
        self.assertEqual(verdict.segment_verdicts[0].segment_id, "first")

    def test_uncovered_sample_is_structural_issue(self):
        segments = [
            MixSegment(id="only_start", matrix=((1,),), start=0, end=1),
        ]
        report = authorize(
            requests=[{"id": "q", "combination": (1,)}],
            allowed=((1,),),
            segments=segments,
            sample_positions=[0, 1, 2],
        )
        self.assertFalse(report.compliant)
        self.assertTrue(any("sample 1" in issue for issue in report.structural_issues))
        self.assertTrue(any("sample 2" in issue for issue in report.structural_issues))


if __name__ == "__main__":
    unittest.main()
