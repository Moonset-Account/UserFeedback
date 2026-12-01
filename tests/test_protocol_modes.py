"""Protocol-mode tests: page-only coordination and combined fault injection."""

import random
import unittest
from fractions import Fraction

from nucleus_gateway import (
    InvalidRequestError,
    NucleusCoordinator,
    Shard,
    ShardTable,
    sample_centralized,
)

from tests._helpers import flatten, make_shards, total_weight


class PageOnlyModeTests(unittest.TestCase):
    def test_coordinator_needs_only_pages_and_summaries(self):
        spec = {"a": {0: 5, 2: 3, 4: 0}, "b": {1: 4, 3: 2, 5: 0}}
        table = ShardTable(make_shards(spec))
        seen = []

        def fetch(shard_id, offset, limit, version):
            page = table.fetch(shard_id, offset, limit, version)
            seen.append(page.to_json())
            return page

        # No table is handed over: the coordinator may only reason from pages.
        coordinator = NucleusCoordinator(shard_ids=["a", "b"], fetch=fetch)
        result = coordinator.sample(1, "1/2", "1/5", page_limit=1)
        reference = sample_centralized(flatten(spec), "1/2", "1/5")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.prefix_weight, reference["prefix_weight"])
        self.assertTrue(seen)

    def test_shard_ids_and_shards_are_mutually_exclusive(self):
        with self.assertRaises(InvalidRequestError):
            NucleusCoordinator(
                [Shard("a", {0: 1})],
                shard_ids=["a"],
                fetch=lambda *args: None,
            )

    def test_fetch_required_with_shard_ids(self):
        with self.assertRaises(InvalidRequestError):
            NucleusCoordinator(shard_ids=["a"])

    def test_empty_or_duplicate_shard_ids_rejected(self):
        with self.assertRaises(InvalidRequestError):
            NucleusCoordinator(shard_ids=[], fetch=lambda *args: None)
        with self.assertRaises(InvalidRequestError):
            NucleusCoordinator(shard_ids=["a", "a"], fetch=lambda *args: None)


class FaultInjectionFuzzTests(unittest.TestCase):
    def test_random_transient_faults_preserve_exact_result(self):
        rng = random.Random(424242)
        for trial in range(120):
            spec = {}
            token = 0
            for index in range(rng.randint(1, 4)):
                shard = {}
                for _ in range(rng.randint(1, 5)):
                    shard[token] = rng.choice([0, 1, 2, 3, 4, 6])
                    token += 1
                spec[f"s{index}"] = shard
            if total_weight(spec) == 0:
                continue
            table = ShardTable(make_shards(spec))
            for shard in table:
                for _ in range(rng.randint(0, 2)):
                    shard.fail_next(1, offset=rng.choice([None, 0, 1]))
            p = Fraction(rng.randrange(1, 11), 10)
            r = Fraction(rng.randrange(0, 100), 100)
            result = NucleusCoordinator(table).sample(
                1, p, r, page_limit=rng.randint(1, 3)
            )
            reference = sample_centralized(flatten(spec), p, r)
            with self.subTest(trial=trial):
                self.assertEqual(result.selected_token, reference["selected_token"])
                self.assertEqual(result.prefix_weight, reference["prefix_weight"])
                self.assertEqual(result.selected_interval, reference["selected_interval"])
                self.assertEqual(
                    [(entry.token_id, entry.weight) for entry in result.prefix],
                    reference["prefix"],
                )
                # Faults armed at offsets the run never needed stay pending;
                # only exactly-once delivery of received entries matters.
                self.assertEqual(len(result.prefix), len({e.token_id for e in result.prefix}))

    def test_interleaved_retries_never_duplicate_offsets_within_a_page_fetch(self):
        rng = random.Random(99)
        for _ in range(40):
            spec = {"a": {0: 4, 1: 3, 2: 2}, "b": {3: 4, 4: 3, 5: 2}}
            table = ShardTable(make_shards(spec))
            table["a"].fail_next(rng.randint(1, 3), offset=1)
            table["b"].fail_next(rng.randint(1, 3), offset=2)
            result = NucleusCoordinator(table).sample(1, "9/10", "1/2", page_limit=1)
            for step in result.steps:
                if step.kind == "page":
                    earlier = [
                        other
                        for other in result.steps[: step.step]
                        if other.kind == "page" and other.shard_id == step.shard_id
                    ]
                    if earlier:
                        self.assertEqual(step.offset, earlier[-1].next_offset)


class UnreadBoundReportTests(unittest.TestCase):
    def test_reports_the_frontmost_of_all_shard_bounds(self):
        # After seeding, a's unread head is token 3 (weight 3) and b's is
        # token 2 (weight 3).  Equal weight, so the smaller token id wins:
        # b owns the frontmost unread bound.
        table = ShardTable(
            [Shard("a", {0: 5, 3: 3, 4: 1}), Shard("b", {1: 6, 2: 3, 5: 1})]
        )
        result = NucleusCoordinator(table).sample(1, "1/2", "0", page_limit=1)
        self.assertEqual(result.unread_bound.shard_id, "b")
        self.assertEqual(result.unread_bound.token_id, 2)
        self.assertEqual(result.unread_bound.weight, 3)
        self.assertEqual(result.unread_bound.unread_entries, 4)

    def test_reports_no_bound_once_every_shard_is_exhausted(self):
        table = ShardTable([Shard("a", {0: 2}), Shard("b", {1: 3})])
        result = NucleusCoordinator(table).sample(1, "1", "0", page_limit=5)
        self.assertIsNone(result.unread_bound.token_id)
        self.assertEqual(result.unread_bound.unread_entries, 0)
        self.assertFalse(result.stops_early)
        # The proof flag lands on the last page that was actually needed.
        self.assertTrue(any(step.stop_proven_after for step in result.steps))

    def test_unread_entries_counter_tracks_remaining_entries(self):
        table = ShardTable([Shard("a", {0: 4, 1: 3, 2: 2}), Shard("b", {3: 1})])
        result = NucleusCoordinator(table).sample(1, "3/10", "0", page_limit=1)
        # total entries 4, pages fetched = 2 (seed), so 2 unread.
        self.assertEqual(result.unread_bound.unread_entries, 4 - result.pages_fetched)
        self.assertTrue(result.stops_early)


class VersionEdgeTests(unittest.TestCase):
    def test_multiple_version_bumps_restart_each_time(self):
        spec = {"a": {0: 6, 1: 4}, "b": {2: 6, 3: 4}}
        table = ShardTable(make_shards(spec))
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            calls["n"] += 1
            page = table.fetch(shard_id, offset, limit, version)
            if calls["n"] in (1, 3):
                for shard in table:
                    shard.publish(version=shard.version + 1)
            return page

        result = NucleusCoordinator(table, fetch=fetch, max_restarts=5).sample(
            1, "1/2", "0", page_limit=1
        )
        self.assertEqual(result.restarts, 2)
        self.assertEqual(result.version, 3)
        reference = sample_centralized(flatten(spec), "1/2", "0")
        self.assertEqual(result.selected_token, reference["selected_token"])

    def test_restart_budget_is_enforced(self):
        spec = {"a": {0: 6, 1: 4}, "b": {2: 6, 3: 4}}
        table = ShardTable(make_shards(spec))

        def fetch(shard_id, offset, limit, version):
            page = table.fetch(shard_id, offset, limit, version)
            for shard in table:
                shard.publish(version=shard.version + 1)
            return page

        with self.assertRaises(Exception) as ctx:
            NucleusCoordinator(table, fetch=fetch, max_restarts=2).sample(
                1, "1/2", "0", page_limit=1
            )
        self.assertIn("vocabulary changed", str(ctx.exception))

    def test_total_weight_zero_in_new_version_cannot_sample(self):
        table = ShardTable([Shard("a", {0: 5}, version=1), Shard("b", {1: 5}, version=1)])
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            page = table.fetch(shard_id, offset, limit, version)
            calls["n"] += 1
            if calls["n"] == 1:
                table["a"].publish({0: 0}, version=2)
                table["b"].publish({1: 0}, version=2)
            return page

        from nucleus_gateway import CannotSampleError

        with self.assertRaises(CannotSampleError):
            NucleusCoordinator(table, fetch=fetch).sample(1, "1/2", "0", page_limit=1)


if __name__ == "__main__":
    unittest.main()
