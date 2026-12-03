"""Hand-computed evidence checks for the exact shared-origin model."""

import unittest
from fractions import Fraction

from forensic_origin import (
    EvidenceModel,
    EvidenceResult,
    Segment,
    Source,
    compute_evidence,
)


def make_sources():
    """Two sources, two gears; see README worked example."""

    return [
        Source(
            "A",
            Fraction(1, 2),
            {
                "g1": {"x": Fraction(1, 2), "y": Fraction(1, 2)},
                "g2": {"x": Fraction(1, 4), "y": Fraction(3, 4)},
            },
        ),
        Source(
            "B",
            Fraction(1, 2),
            {
                "g1": {"x": Fraction(3, 4), "y": Fraction(1, 4)},
                "g2": {"x": Fraction(1, 2), "y": Fraction(1, 2)},
            },
        ),
    ]


class HandComputedTests(unittest.TestCase):
    def test_single_source_always_ratio_one(self):
        source = Source(
            "only",
            1,
            {
                "g1": {"a": Fraction(3, 5), "b": Fraction(2, 5), "c": 0},
            },
        )
        segments = [Segment("s1", "p1", "a"), Segment("s2", "p1", "b")]
        result = compute_evidence([source], segments)
        self.assertEqual(result.shared, Fraction(3, 5) * Fraction(2, 5))
        self.assertEqual(result.shared, result.independent)
        self.assertEqual(result.ratio, 1)

    def test_same_session_two_symbols_ratio_14_15(self):
        """Shared 7/32, independent 15/64; ratio 14/15."""

        result = compute_evidence(
            make_sources(),
            [Segment("s1", "p1", "x"), Segment("s2", "p1", "y")],
        )
        self.assertEqual(result.shared, Fraction(7, 32))
        self.assertEqual(result.independent, Fraction(15, 64))
        self.assertEqual(result.ratio, Fraction(14, 15))
        self.assertFalse(result.favors_shared)

    def test_separate_sessions_ratio_15_16(self):
        """Shared 15/64, independent 1/4; ratio 15/16."""

        result = compute_evidence(
            make_sources(),
            [Segment("s1", "p1", "x"), Segment("s2", "p2", "y")],
        )
        self.assertEqual(result.shared, Fraction(15, 64))
        self.assertEqual(result.independent, Fraction(1, 4))
        self.assertEqual(result.ratio, Fraction(15, 16))

    def test_same_vs_separate_session_strength_differs(self):
        same = compute_evidence(
            make_sources(),
            [Segment("s1", "p1", "x"), Segment("s2", "p1", "y")],
        )
        separate = compute_evidence(
            make_sources(),
            [Segment("s1", "p1", "x"), Segment("s2", "p2", "y")],
        )
        self.assertNotEqual(same.shared, separate.shared)
        self.assertNotEqual(same.ratio, separate.ratio)
        self.assertEqual(same.shared, Fraction(7, 32))
        self.assertEqual(separate.shared, Fraction(15, 64))

    def test_distinctive_source_with_shared_match(self):
        """One gear: A gives x .9, B gives y .9, both segments same source."""

        sources = [
            Source("A", "1/2", {"g": {"x": "9/10", "y": "1/10"}}),
            Source("B", "1/2", {"g": {"x": "1/10", "y": "9/10"}}),
        ]
        mixed = compute_evidence(
            sources,
            [Segment("s1", "p1", "x"), Segment("s2", "p1", "y")],
        )
        self.assertEqual(mixed.shared, Fraction(9, 100))
        self.assertEqual(mixed.independent, Fraction(1, 4))
        self.assertEqual(mixed.ratio, Fraction(9, 25))

        matched = compute_evidence(
            sources,
            [Segment("s1", "p1", "x"), Segment("s2", "p1", "x")],
        )
        self.assertEqual(matched.shared, Fraction(41, 100))
        self.assertEqual(matched.independent, Fraction(1, 4))
        self.assertEqual(matched.ratio, Fraction(41, 25))
        self.assertTrue(matched.favors_shared)

    def test_fixed_gear_record_equals_concentrated_prior(self):
        segments = [Segment("s1", "p1", "x"), Segment("s2", "p1", "y")]
        recorded = compute_evidence(
            make_sources(), segments, gear_records={"p1": "g1"}
        )
        concentrated = compute_evidence(
            make_sources(),
            segments,
            gear_prior={"g1": 1, "g2": 0},
        )
        self.assertEqual(recorded, concentrated)
        self.assertEqual(recorded.shared, Fraction(7, 32))
        self.assertEqual(recorded.independent, Fraction(15, 64))

    def test_result_is_an_evidence_result(self):
        result = compute_evidence(
            make_sources(), [Segment("s1", "p1", "x")]
        )
        self.assertIsInstance(result, EvidenceResult)
        self.assertEqual(
            result.as_dict(),
            {
                "shared": result.shared,
                "independent": result.independent,
                "ratio": result.ratio,
            },
        )


if __name__ == "__main__":
    unittest.main()
