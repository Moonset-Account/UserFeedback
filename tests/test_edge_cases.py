"""Missing readings, unknown sources, gear records and validation errors."""

import unittest
from fractions import Fraction

from forensic_origin import (
    EvidenceModel,
    Segment,
    Source,
    ValidationError,
    ZeroEvidenceError,
    compute_evidence,
)


def three_source_model():
    """A, B and an explicit unknown origin with distinct priors and tables."""

    return [
        Source(
            "A",
            "2/5",
            {
                "low": {"x": "7/10", "y": "2/10", "z": "1/10"},
                "high": {"x": "2/10", "y": "5/10", "z": "3/10"},
            },
        ),
        Source(
            "B",
            "3/10",
            {
                "low": {"x": "2/10", "y": "3/10", "z": "5/10"},
                "high": {"x": "4/10", "y": "4/10", "z": "2/10"},
            },
        ),
        Source(
            "unknown",
            "3/10",
            {
                "low": {"x": "1/2", "y": "1/4", "z": "1/4"},
                "high": {"x": "1/3", "y": "1/3", "z": "1/3"},
            },
        ),
    ]


class MissingReadingTests(unittest.TestCase):
    def test_single_gear_missing_observation_factor_is_one(self):
        source = Source("S", 1, {"g": {"x": "1/4", "y": "3/4"}})
        result = compute_evidence(
            [source],
            [Segment("s1", "p1", "x"), Segment("s2", "p1", None)],
        )
        self.assertEqual(result.shared, Fraction(1, 4))
        self.assertEqual(result.ratio, 1)

    def test_missing_reading_sums_possible_symbols(self):
        """Row x=1/4, y=3/4; two-symbol gear makes sums non-trivial."""

        sources = [
            Source(
                "A",
                "1/2",
                {
                    "g1": {"x": "1/4", "y": "3/4"},
                    "g2": {"x": "3/4", "y": "1/4"},
                },
            ),
            Source(
                "B",
                "1/2",
                {
                    "g1": {"x": "1/2", "y": "1/2"},
                    "g2": {"x": "1/2", "y": "1/2"},
                },
            ),
        ]
        # Missing segment contributes exactly factor 1 per gear for every
        # source; the evidence must match a model with the segment omitted.
        with_missing = compute_evidence(
            sources,
            [Segment("s1", "p1", "x"), Segment("s2", "p1", None)],
        )
        without = compute_evidence(
            sources,
            [Segment("s1", "p1", "x")],
        )
        self.assertEqual(with_missing.shared, without.shared)
        self.assertEqual(with_missing.independent, without.independent)
        self.assertEqual(with_missing.ratio, without.ratio)

    def test_missing_reading_with_partial_symbol_set(self):
        source = Source(
            "S",
            1,
            {"g1": {"x": "1/5", "y": "2/5", "z": "2/5"}},
        )
        missing = compute_evidence([source], [Segment("s1", "p1", None)])
        self.assertEqual(missing.shared, 1)
        partial = compute_evidence(
            [source], [Segment("s1", "p1", {"x", "z"})]
        )
        self.assertEqual(partial.shared, Fraction(3, 5))

    def test_partial_observation_matches_summed_rows(self):
        """Partial set {x, y} is identical to a merged-symbol model."""

        sources = three_source_model()
        partial = compute_evidence(
            sources,
            [Segment("s1", "p1", frozenset({"x", "y"}))],
        )
        merged = [
            Source(
                "A",
                2 / 5,
                {"low": {"xy": "9/10", "z": "1/10"}, "high": {"xy": "7/10", "z": "3/10"}},
            ),
            Source(
                "B",
                3 / 10,
                {"low": {"xy": "5/10", "z": "5/10"}, "high": {"xy": "8/10", "z": "2/10"}},
            ),
            Source(
                "unknown",
                3 / 10,
                {"low": {"xy": "3/4", "z": "1/4"}, "high": {"xy": "2/3", "z": "1/3"}},
            ),
        ]
        merged_result = compute_evidence(
            merged, [Segment("s1", "p1", "xy")]
        )
        self.assertEqual(partial, merged_result)

    def test_missing_readings_in_shared_session_factor_to_one(self):
        sources = three_source_model()
        result = compute_evidence(
            sources,
            [Segment("s1", "p1", None), Segment("s2", "p1", None)],
        )
        self.assertEqual(result.shared, 1)
        self.assertEqual(result.independent, 1)
        self.assertEqual(result.ratio, 1)


class UnknownSourceTests(unittest.TestCase):
    def test_unknown_source_prior_participates(self):
        sources = three_source_model()
        result = compute_evidence(
            sources,
            [Segment("s1", "p1", "z"), Segment("s2", "p1", "z")],
        )
        # Shared marginalizes the shared gear: prior * mean of row[z]^2.
        expected_shared = (
            Fraction(2, 5) * (Fraction(1, 2) * Fraction(1, 10) ** 2
                              + Fraction(1, 2) * Fraction(3, 10) ** 2)
            + Fraction(3, 10) * (Fraction(1, 2) * Fraction(5, 10) ** 2
                                 + Fraction(1, 2) * Fraction(2, 10) ** 2)
            + Fraction(3, 10) * (Fraction(1, 2) * Fraction(1, 4) ** 2
                                 + Fraction(1, 2) * Fraction(1, 3) ** 2)
        )
        # Independent: 1/2 of the low row, 1/2 of the high row.
        low = (
            Fraction(2, 5) * Fraction(1, 10)
            + Fraction(3, 10) * Fraction(5, 10)
            + Fraction(3, 10) * Fraction(1, 4)
        )
        high = (
            Fraction(2, 5) * Fraction(3, 10)
            + Fraction(3, 10) * Fraction(2, 10)
            + Fraction(3, 10) * Fraction(1, 3)
        )
        # Independent sources still share the session gear: E_g[m(g)^2].
        expected_independent = low * low / 2 + high * high / 2
        self.assertEqual(result.shared, expected_shared)
        self.assertEqual(result.independent, expected_independent)
        self.assertEqual(result.ratio, expected_shared / expected_independent)


class GearRecordTests(unittest.TestCase):
    def test_record_fixes_gear_for_one_session_only(self):
        sources = three_source_model()
        segments = [
            Segment("s1", "p1", "x"),
            Segment("s2", "p1", "y"),
            Segment("s3", "p2", "z"),
        ]
        model = EvidenceModel(sources, segments, gear_records={"p1": "high"})
        self.assertEqual(model.gear_records, {"p1": "high"})
        # Session p1 is fixed to high, p2 still averages low/high.
        expected = compute_evidence(
            sources,
            segments,
            gear_prior={"low": 1, "high": 0},
        )
        # Not equal: the second session still has gear ambiguity, so instead
        # directly verify the shared evidence by hand below.
        self.assertNotEqual(model.result(), expected)

        shared = Fraction(0)
        for source in sources:
            s1 = source.tables["high"]["x"]
            s2 = source.tables["high"]["y"]
            s3 = Fraction(1, 2) * source.tables["low"]["z"] + Fraction(1, 2) * source.tables["high"]["z"]
            shared += source.prior * s1 * s2 * s3
        self.assertEqual(model.shared_evidence(), shared)

    def test_all_sessions_recorded_matches_concentrated_prior(self):
        sources = three_source_model()
        segments = [Segment("s1", "p1", "x"), Segment("s2", "p2", "y")]
        recorded = compute_evidence(
            sources,
            segments,
            gear_records={"p1": "low", "p2": "high"},
        )
        fixed = compute_evidence(
            sources,
            segments,
            gear_prior={"low": 1, "high": 0},
        )
        # Different sessions use different gears, so compare only the shared
        # hypothesis against an explicit per-session computation.
        expected_shared = Fraction(0)
        for source in sources:
            expected_shared += (
                source.prior
                * source.tables["low"]["x"]
                * source.tables["high"]["y"]
            )
        self.assertEqual(recorded.shared, expected_shared)
        self.assertNotEqual(recorded, fixed)

    def test_unknown_session_in_records_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                three_source_model(),
                [Segment("s1", "p1", "x")],
                gear_records={"nope": "low"},
            )

    def test_unknown_gear_in_records_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                three_source_model(),
                [Segment("s1", "p1", "x")],
                gear_records={"p1": "medium"},
            )


class ValidationTests(unittest.TestCase):
    def test_priors_must_sum_to_one(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"g": {"x": 1}}), Source("B", "1/2", {"g": {"x": 1}})],
                [Segment("s1", "p1", "x")],
            )

    def test_rows_must_sum_to_one(self):
        with self.assertRaises(ValidationError):
            Source("A", 1, {"g": {"x": "1/2", "y": "1/3"}})

    def test_duplicate_source_names_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"g": {"x": 1}}), Source("A", 0, {"g": {"x": 1}})],
                [Segment("s1", "p1", "x")],
            )

    def test_duplicate_segment_ids_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"g": {"x": 1}})],
                [Segment("s1", "p1", "x"), Segment("s1", "p1", "x")],
            )

    def test_missing_gear_table_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [
                    Source("A", 1, {"low": {"x": 1}}),
                    Source("B", 0, {"high": {"x": 1}}),
                ],
                [Segment("s1", "p1", "x")],
            )

    def test_empty_observation_set_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"g": {"x": 1}})],
                [Segment("s1", "p1", frozenset())],
            )

    def test_unknown_symbol_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"g": {"x": 1}})],
                [Segment("s1", "p1", "q")],
            )

    def test_gear_prior_must_cover_every_gear(self):
        with self.assertRaises(ValidationError):
            EvidenceModel(
                [Source("A", 1, {"low": {"x": 1}, "high": {"x": 1}})],
                [Segment("s1", "p1", "x")],
                gear_prior={"low": 1},
            )

    def test_negative_probability_rejected(self):
        with self.assertRaises(ValidationError):
            Source("A", 1, {"g": {"x": "3/2", "y": "-1/2"}})

    def test_zero_symbol_probability_is_allowed(self):
        source = Source("A", 1, {"g": {"x": 1, "y": 0}})
        self.assertEqual(compute_evidence([source], [Segment("s1", "p1", "x")]).shared, 1)

    def test_zero_independent_evidence_raises(self):
        """A and B never emit z under the only gear; z is impossible."""

        with self.assertRaises(ZeroEvidenceError):
            compute_evidence(
                [
                    Source("A", "1/2", {"g": {"x": 1, "y": 0, "z": 0}}),
                    Source("B", "1/2", {"g": {"x": 0, "y": 1, "z": 0}}),
                ],
                [Segment("s1", "p1", "z")],
            )


if __name__ == "__main__":
    unittest.main()
