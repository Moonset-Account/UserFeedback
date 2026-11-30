"""Normal-path tests: barrier statistics against a single-process reference."""

from __future__ import annotations

import unittest

import normstats
from helpers import WorkspaceCase
from reference import SplitRNG, ref_mean_popvar, ref_running, ref_unbiased_var


class BarrierNormalizationTests(WorkspaceCase):
    def test_unequal_micro_batches_match_single_process(self) -> None:
        norm = self.normalizer()
        norm.announce("step-1", 3)
        rng = SplitRNG(7)
        shards = [
            [rng.uniform(-2, 2) for _ in range(5)],
            [rng.uniform(-2, 2) for _ in range(11)],
            [rng.uniform(-2, 2) for _ in range(2)],   # last shard padded below
        ]
        for slot, values in enumerate(shards, start=1):
            self.assertTrue(norm.submit(
                self.attempt("step-1", slot, 1, c=self.summary(values))
            ).accepted)
        result = norm.commit("step-1")
        flat = [v for shard in shards for v in shard]
        mean, popvar = ref_mean_popvar(flat)
        self.assertStatsClose(result.stats, "c", mean, popvar, count=len(flat))
        # The running variance over exactly this step is the single-process
        # unbiased variance of the same concatenated samples.
        self.assertClose(norm.running("c").variance, ref_unbiased_var(flat))
        self.assertEqual(norm.running("c").count, len(flat))

    def test_partial_step_stats_are_available_before_commit(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 3.0])))
        partial = norm.stats("s")
        self.assertEqual(partial["c"].count, 2)
        self.assertClose(partial["c"].mean, 2.0)
        self.assertClose(partial["c"].population_variance, 1.0)
        norm.submit(self.attempt("s", 2, 1, c=self.summary([5.0, 7.0])))
        final = norm.commit("s")
        self.assertStatsClose(final.stats, "c", 4.0, 5.0, count=4)

    def test_commit_is_idempotent(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([2.0, 4.0])))
        first = norm.commit("s")
        variance_after_first = norm.running("c").variance
        for _ in range(5):
            again = norm.commit("s")
            self.assertEqual(again.stats["c"].count, first.stats["c"].count)
        self.assertEqual(norm.running("c").variance, variance_after_first)

    def test_multiple_channels_are_independent(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1, a=self.summary([1.0, 2.0]),
                                 b=self.summary([10.0, 20.0, 30.0])))
        norm.submit(self.attempt("s", 2, 1, a=self.summary([3.0, 4.0]),
                                 b=self.summary([40.0])))
        result = norm.commit("s")
        self.assertStatsClose(result.stats, "a", 2.5, 1.25, count=4)
        self.assertStatsClose(result.stats, "b", 25.0, 125.0, count=4)
        self.assertEqual(set(result.updated_channels), {"a", "b"})

    def test_declared_order_is_enforced(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.announce("s2", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 2.0])))
        norm.submit(self.attempt("s2", 1, 1, c=self.summary([3.0, 4.0])))
        with self.assertRaises(normstats.StepStateError):
            norm.commit("s2")
        norm.commit("s1")
        norm.commit("s2")
        self.assertEqual(norm.running("c").count, 4)

    def test_barrier_combines_with_sibling_stats(self) -> None:
        """combine(sibling, own) reproduces the barrier statistics."""
        norm = self.normalizer()
        norm.announce("s", 3)
        own = self.summary([3.0, 6.0, 9.0], padding=1)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0])))
        norm.submit(self.attempt("s", 2, 1, c=self.summary([2.0, 4.0])))
        siblings = norm.sibling_stats("s", 3)
        self.assertEqual(siblings["c"].count, 3)
        norm.submit(self.attempt("s", 3, 1, c=own))
        final = norm.commit("s")
        merged = normstats.combine(siblings,
                                   normstats.StepStats("s", {
                                       "c": normstats.ChannelStepStats(
                                           "c", own.count, own.total,
                                           own.sum_sq, own.total / own.count,
                                           0.0, dict(own.mask_groups))}))
        self.assertClose(merged["c"].count, final.stats["c"].count)
        self.assertClose(merged["c"].mean, final.stats["c"].mean)
        self.assertClose(merged["c"].population_variance,
                         final.stats["c"].population_variance)


class RunningStatisticsTests(WorkspaceCase):
    def test_running_variance_is_unbiased_and_per_step(self) -> None:
        norm = self.normalizer()
        chunks = [
            [1.0, 2.0, 3.0],
            [10.0],
            [4.0, 4.0, 4.0, 4.0],
        ]
        for index, chunk in enumerate(chunks, start=1):
            step = f"s{index}"
            norm.announce(step, 1)
            norm.submit(self.attempt(step, 1, 1, c=self.summary(chunk)))
            norm.commit(step)
        expected = ref_running(chunks)
        self.assertEqual(len(expected), 3)
        # Final running variance equals the single-process value of all chunks.
        flat = [v for chunk in chunks for v in chunk]
        self.assertClose(norm.running("c").variance, ref_unbiased_var(flat))
        self.assertEqual(norm.running("c").count, len(flat))
        self.assertClose(norm.running("c").variance, expected[-1])

    def test_running_variance_keeps_value_below_two_samples(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([5.0])))
        first = norm.commit("s1")
        self.assertEqual(dict(first.held_channels), {"c": "fewer_than_two_running"})
        self.assertEqual(norm.running("c").variance, 0.0)
        self.assertEqual(norm.running("c").count, 1)

        norm.announce("s2", 1)
        norm.submit(self.attempt("s2", 1, 1, c=self.summary([7.0])))
        norm.commit("s2")
        self.assertClose(norm.running("c").variance, 2.0)
        self.assertEqual(norm.running("c").count, 2)

    def test_running_variance_never_updates_twice_for_one_step(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 3.0])))
        norm.commit("s1")
        snapshot = norm.running("c").as_dict()
        # A second commit, a stale report, and a duplicate all leave it alone.
        norm.commit("s1")
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([99.0])))
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 3.0])))
        self.assertEqual(norm.running("c").as_dict(), snapshot)


if __name__ == "__main__":
    unittest.main()
