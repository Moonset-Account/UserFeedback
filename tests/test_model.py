"""Tests for Batch/Medium/Observation validation and listing construction."""

import unittest

from forensic_ts import (
    Batch,
    DirectoryListing,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RoundingMode,
    RoundingSpec,
)


def media_set():
    return [
        MediumProfile("M1", RoundingSpec(RoundingMode.FLOOR, 2),
                      RoundingSpec(RoundingMode.FLOOR, 2), Interval(-1, 1)),
        MediumProfile("M2", RoundingSpec(RoundingMode.EXACT, 1),
                      RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0)),
        MediumProfile("M3", RoundingSpec(RoundingMode.FLOOR, 10),
                      RoundingSpec(RoundingMode.ROUND, 4), Interval(-30, 30)),
    ]


class TestModelValidation(unittest.TestCase):
    def test_valid_three_media_batch(self):
        batch = Batch(
            media=media_set(),
            files=["a", "b"],
            observations=[
                Observation("a", "M1", Field.CREATED, 100),
                Observation("a", "M2", Field.MODIFIED, None),
            ],
        )
        self.assertEqual(len(batch.media), 3)
        self.assertEqual(batch.candidate_channels(), [("M1", "M2"), ("M1", "M3"),
                                                      ("M2", "M1"), ("M2", "M3"),
                                                      ("M3", "M1"), ("M3", "M2")])

    def test_duplicate_medium_ids_rejected(self):
        bad = [
            MediumProfile("M1", RoundingSpec(), RoundingSpec(), Interval(0, 0)),
            MediumProfile("M1", RoundingSpec(), RoundingSpec(), Interval(0, 0)),
        ]
        with self.assertRaises(ValueError):
            Batch(media=bad, files=["a"], observations=[])

    def test_unknown_medium_and_file_rejected(self):
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"],
                  observations=[Observation("a", "NOPE", Field.CREATED, 1)])
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"],
                  observations=[Observation("ghost", "M1", Field.CREATED, 1)])

    def test_duplicate_observation_rejected(self):
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"], observations=[
                Observation("a", "M1", Field.CREATED, 1),
                Observation("a", "M1", Field.CREATED, 2),
            ])

    def test_channel_validation(self):
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"], observations=[],
                  channel=("M1", "M1"))
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"], observations=[],
                  channel=("M1", "X"))

    def test_empty_files_or_media_rejected(self):
        with self.assertRaises(ValueError):
            Batch(media=[], files=["a"], observations=[])
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=[], observations=[])

    def test_interval_requires_lo_le_hi(self):
        with self.assertRaises(ValueError):
            Interval(10, 1)
        self.assertTrue(Interval(1, 10).contains(5))
        self.assertIsNone(Interval(0, 5).intersect(Interval(6, 10)))
        self.assertEqual(Interval(0, 10).intersect(Interval(5, 15)), Interval(5, 10))

    def test_observation_value_type(self):
        with self.assertRaises(TypeError):
            Observation("a", "M1", Field.CREATED, 1.5)  # type: ignore[arg-type]
        self.assertEqual(Observation("a", "M1", "created", 1).field, Field.CREATED)

    def test_from_listings_builds_sparse_observations(self):
        listings = [
            DirectoryListing("M1", {"a": {Field.CREATED: 100, Field.MODIFIED: None}}),
            DirectoryListing("M2", {"a": {Field.MODIFIED: 200},
                                    "b": {Field.CREATED: 300}}),
        ]
        batch = Batch.from_listings(media_set(), ["a", "b"], listings)
        ids = {(o.file, o.medium, o.field, o.value) for o in batch.observations}
        self.assertIn(("a", "M1", Field.CREATED, 100), ids)
        self.assertIn(("a", "M1", Field.MODIFIED, None), ids)
        self.assertIn(("b", "M2", Field.CREATED, 300), ids)
        # M3 has no listing at all -> absent directory observations.
        self.assertFalse(any(o.medium == "M3" for o in batch.observations))

    def test_from_listings_unknown_medium_rejected(self):
        with self.assertRaises(ValueError):
            Batch.from_listings(
                media_set(), ["a"],
                [DirectoryListing("GHOST", {"a": {Field.CREATED: 1}})],
            )

    def test_duplicate_tool_ids_rejected(self):
        from forensic_ts import CopyTool, RuleKind
        tools = [CopyTool("t", RuleKind.PRESERVE, RuleKind.PRESERVE),
                 CopyTool("t", RuleKind.PRESERVE, RuleKind.PRESERVE)]
        with self.assertRaises(ValueError):
            Batch(media=media_set(), files=["a"], observations=[], tools=tools)


if __name__ == "__main__":
    unittest.main()
