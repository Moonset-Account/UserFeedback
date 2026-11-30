"""Padding / valid-mask boundaries and degenerate channel cases."""

from __future__ import annotations

import unittest

import normstats
from helpers import WorkspaceCase
from reference import ref_mean_popvar, ref_unbiased_var


class MaskTests(WorkspaceCase):
    def test_padding_samples_are_excluded_from_statistics(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        # Slot 1: 4 valid samples, no padding.
        norm.submit(self.attempt("s", 1, 1, c=self.summary(
            [1.0, 2.0, 3.0, 4.0], padding=0)))
        # Slot 2 (last micro-batch): 2 valid samples, 6 padding samples whose
        # values are irrelevant and must not affect mean or variance.
        norm.submit(self.attempt("s", 2, 1, c=self.summary(
            [5.0, 6.0], padding=6)))
        result = norm.commit("s")
        mean, popvar = ref_mean_popvar([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        self.assertStatsClose(result.stats, "c", mean, popvar, count=6)
        self.assertEqual(result.stats["c"].mask_groups["padding"], 6)
        self.assertEqual(result.stats["c"].mask_groups["valid"], 6)
        self.assertClose(norm.running("c").variance,
                         ref_unbiased_var([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]))

    def test_channel_entirely_padding_in_one_channel(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1,
                                 a=self.summary([1.0, 2.0]),
                                 pad=self.summary([], padding=4)))
        norm.submit(self.attempt("s", 2, 1,
                                 a=self.summary([3.0, 4.0]),
                                 pad=self.summary([], padding=6)))
        result = norm.commit("s")
        self.assertStatsClose(result.stats, "a", 2.5, 1.25, count=4)
        # All-padding channel: no mean/variance, nothing folded into running.
        self.assertIsNone(result.stats["pad"].mean)
        self.assertIsNone(result.stats["pad"].population_variance)
        self.assertEqual(result.stats["pad"].count, 0)
        self.assertEqual(result.stats["pad"].mask_groups["padding"], 10)
        self.assertEqual(dict(result.skipped_channels), {"pad": "all_padding"})
        self.assertEqual(norm.running("pad").count, 0)

    def test_all_padding_channel_keeps_previous_running_value(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([2.0, 4.0, 6.0])))
        norm.commit("s1")
        before = norm.running("c").as_dict()
        norm.announce("s2", 1)
        norm.submit(self.attempt("s2", 1, 1, c=self.summary([], padding=8)))
        result = norm.commit("s2")
        self.assertEqual(dict(result.skipped_channels), {"c": "all_padding"})
        self.assertEqual(norm.running("c").as_dict(), before)

    def test_channel_missing_from_one_micro_batch(self) -> None:
        """A channel absent from a slot simply contributes nothing to it."""
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0])))
        norm.submit(self.attempt("s", 2, 1))  # no channels at all
        result = norm.commit("s")
        self.assertStatsClose(result.stats, "c", 1.5, 0.25, count=2)

    def test_single_valid_sample_in_step(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([42.0], padding=3)))
        result = norm.commit("s")
        self.assertStatsClose(result.stats, "c", 42.0, 0.0, count=1)
        self.assertEqual(norm.running("c").variance, 0.0)
        self.assertEqual(dict(result.held_channels), {"c": "fewer_than_two_running"})

    def test_empty_step_with_no_samples_at_all(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.submit(self.attempt("s", 1, 1))  # no channels
        result = norm.commit("s")
        self.assertEqual(dict(result.stats.channels), {})
        self.assertEqual(dict(result.skipped_channels), {})
        self.assertEqual(norm.running("c").count, 0)


class ValidationTests(WorkspaceCase):
    def test_zero_count_with_mass_is_rejected(self) -> None:
        with self.assertRaises(normstats.ValidationError):
            normstats.ChannelSummary(0, 1.0, 1.0)

    def test_inconsistent_summary_is_rejected(self) -> None:
        # sum_sq must be >= total**2 / count
        with self.assertRaises(normstats.ValidationError):
            normstats.ChannelSummary(2, 4.0, 1.0)

    def test_negative_count_is_rejected(self) -> None:
        with self.assertRaises(normstats.ValidationError):
            normstats.ChannelSummary(-1, 0.0, 0.0)

    def test_mask_valid_must_match_count(self) -> None:
        with self.assertRaises(normstats.ValidationError):
            normstats.ChannelSummary(3, 3.0, 3.0, {"valid": 2})

    def test_duplicate_group_names_rejected(self) -> None:
        with self.assertRaises(normstats.ValidationError):
            normstats.ChannelSummary(1, 1.0, 1.0, [("g", 1), ("g", 1)])

    def test_unknown_step_raises(self) -> None:
        norm = self.normalizer()
        with self.assertRaises(normstats.StepStateError):
            norm.stats("nope")

    def test_commit_incomplete_raises(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 3)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0])))
        with self.assertRaises(normstats.StepStateError):
            norm.commit("s")

    def test_announce_with_different_slots_raises(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.announce("s", 2)  # same is fine
        with self.assertRaises(normstats.StepStateError):
            norm.announce("s", 3)


if __name__ == "__main__":
    unittest.main()
