"""Tests for the incremental pull protocol and nucleus selection."""

import random
import unittest
from fractions import Fraction

from nucleus_gateway import (
    CannotSampleError,
    InvalidRequestError,
    NucleusCoordinator,
    Page,
    PageEntry,
    ProtocolError,
    Shard,
    ShardTable,
    StaleVersionError,
    sample_centralized,
)

from tests._helpers import (
    RecordingFetch,
    first_provable_page,
    flatten,
    make_shards,
    total_weight,
)


def build(spec, **kwargs):
    table = ShardTable(make_shards(spec, **kwargs))
    recorder = RecordingFetch(table)
    return table, recorder, NucleusCoordinator(table, fetch=recorder)


def delivered_pages(recorder):
    return list(recorder.pages)


class CentralizedAgreementTests(unittest.TestCase):
    def test_randomized_vocabularies_match_exact_reference(self):
        rng = random.Random(20261202)
        for trial in range(200):
            shard_count = rng.randint(1, 4)
            spec = {}
            token = 0
            for index in range(shard_count):
                shard = {}
                for _ in range(rng.randint(0, 6)):
                    weight = rng.choice([0, 0, 1, 2, 3, 5, 7])
                    shard[token] = Fraction(weight, rng.choice([1, 2, 3]))
                    token += 1
                spec[f"s{index}"] = shard
            if not any(shard for shard in spec.values()):
                spec["s0"] = {0: 1}
            table = ShardTable(make_shards(spec))
            flat = flatten(spec)
            total = total_weight(spec)
            if total == 0:
                continue
            p = Fraction(rng.choice([1, 2, 3, 4, 5, 7, 9, 10]), rng.choice([1, 2, 3, 4, 5, 7, 10]))
            if p > 1:
                p = Fraction(1)
            r = Fraction(rng.randrange(0, 1000), 1000)
            page_limit = rng.randint(1, 4)
            coordinator = NucleusCoordinator(table)
            result = coordinator.sample(1, p, r, page_limit=page_limit)
            reference = sample_centralized(flat, p, r)
            with self.subTest(trial=trial, p=p, r=r):
                self.assertEqual(result.selected_token, reference["selected_token"])
                self.assertEqual(result.prefix_weight, reference["prefix_weight"])
                self.assertEqual(result.total_weight, reference["total_weight"])
                self.assertEqual(result.threshold, reference["threshold"])
                self.assertEqual(result.selected_interval, reference["selected_interval"])
                self.assertEqual(
                    [(entry.token_id, entry.weight) for entry in result.prefix],
                    reference["prefix"],
                )

    def test_all_page_limits_agree(self):
        spec = {
            "a": {0: "5", 4: "1/2", 9: 0},
            "b": {1: "5", 5: "3", 10: "1/3"},
            "c": {2: "5", 3: "4", 6: "0", 7: "1/6"},
        }
        flat = flatten(spec)
        baseline = None
        for page_limit in (1, 2, 3, 10):
            result = NucleusCoordinator(ShardTable(make_shards(spec))).sample(
                1, "1/2", "3/7", page_limit=page_limit
            )
            reference = sample_centralized(flat, "1/2", "3/7")
            self.assertEqual(result.selected_token, reference["selected_token"])
            if baseline is None:
                baseline = result
            else:
                self.assertEqual(result.prefix, baseline.prefix)
                self.assertEqual(result.prefix_weight, baseline.prefix_weight)


class TieBoundaryTests(unittest.TestCase):
    def test_threshold_lands_between_cross_shard_equal_weights(self):
        # Three tokens of weight 2 across two shards; threshold 3 cuts the tie.
        spec = {"a": {1: 2}, "b": {2: 2, 3: 2}}
        _, recorder, coordinator = build(spec)
        result = coordinator.sample(1, Fraction(1, 2), Fraction(0), page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [1, 2])
        self.assertEqual(result.prefix_weight, 4)
        self.assertEqual(result.pages_fetched, 2)  # one seed page each, no extra
        self.assertTrue(result.stops_early)
        self.assertEqual(result.unread_bound.token_id, 3)
        self.assertEqual(result.unread_bound.weight, 2)
        self.assertEqual(len(delivered_pages(recorder)), 2)

    def test_threshold_exactly_equals_single_tied_weight(self):
        spec = {"a": {1: 2}, "b": {2: 2, 3: 2}}
        _, recorder, coordinator = build(spec)
        result = coordinator.sample(1, Fraction(1, 3), Fraction(0), page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [1])
        self.assertEqual(result.prefix_weight, 2)
        self.assertTrue(result.stops_early)
        # b's seed page necessarily delivered tied token 2, but the prefix
        # still ends at token 1: the tie itself never enters the prefix.
        self.assertEqual(len(recorder.pages), 2)
        self.assertEqual([e.token_id for e in recorder.pages[1].entries], [2])
        self.assertEqual((result.unread_bound.weight, result.unread_bound.token_id), (2, 3))

    def test_zero_weight_tail_is_never_part_of_the_prefix(self):
        spec = {"a": {1: 3, 2: 0}, "b": {3: 0, 4: 0}}
        _, _, coordinator = build(spec)
        result = coordinator.sample(1, Fraction(1), Fraction(1, 2), page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [1])
        self.assertEqual(result.selected_token, 1)
        self.assertTrue(result.stops_early)
        self.assertEqual(result.unread_bound.weight, 0)

    def test_global_token_ascending_breaks_weight_ties_across_shards(self):
        spec = {"z": {8: 1, 2: 1}, "y": {5: 1, 0: 1}}
        _, _, coordinator = build(spec)
        result = coordinator.sample(1, Fraction(1), Fraction(0), page_limit=2)
        self.assertEqual([e.token_id for e in result.prefix], [0, 2, 5, 8])

    def test_half_open_interval_mapping(self):
        spec = {"a": {1: 2, 2: 2, 3: 2}}
        _, _, coordinator = build(spec)
        cases = [
            ("0", 1, (0, 2)),
            ("1/3", 2, (2, 4)),
            ("1/2", 2, (2, 4)),
            ("2/3", 3, (4, 6)),
        ]
        for r, token, interval in cases:
            result = coordinator.sample(1, Fraction(1), Fraction(r), page_limit=2)
            self.assertEqual(result.selected_token, token)
            self.assertEqual(result.selected_interval, tuple(Fraction(v) for v in interval))
            # Half-open: the right endpoint belongs to the next token.
            self.assertLess(result.selected_interval[0], result.selected_interval[1])
            self.assertTrue(
                result.selected_interval[0] <= Fraction(r) * result.prefix_weight
                < result.selected_interval[1]
            )


class ZeroWeightTests(unittest.TestCase):
    def test_zero_total_weight_cannot_sample(self):
        _, _, coordinator = build({"a": {1: 0, 2: 0}, "b": {3: 0}})
        with self.assertRaises(CannotSampleError):
            coordinator.sample(1, "1/2", "0")

    def test_single_zero_shard_cannot_sample(self):
        _, _, coordinator = build({"a": {}})
        with self.assertRaises(CannotSampleError):
            coordinator.sample(1, "1", "0")

    def test_zero_weights_still_force_total_knowledge_but_not_prefix(self):
        spec = {"a": {0: 0, 1: 0, 2: 4}, "b": {3: 0}}
        _, recorder, coordinator = build(spec)
        result = coordinator.sample(1, "1/4", "0", page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [2])
        self.assertEqual(result.selected_token, 2)
        # Only the minimum needed: both shards seeded, no further pages.
        self.assertEqual(result.pages_fetched, 2)
        self.assertEqual(len(recorder.pages), 2)


class StopRuleTests(unittest.TestCase):
    def test_p_one_without_zero_tail_reads_everything(self):
        spec = {"a": {1: 1, 2: 2}, "b": {3: 3}}
        _, _, coordinator = build(spec)
        result = coordinator.sample(1, "1", "1/2", page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [3, 2, 1])
        self.assertFalse(result.stops_early)
        self.assertIsNone(result.unread_bound.token_id)

    def test_p_one_with_zero_tail_stops_before_zero_entries(self):
        spec = {"a": {1: 1, 2: 2}, "b": {3: 3, 4: 0, 5: 0}}
        _, _, coordinator = build(spec)
        result = coordinator.sample(1, "1", "1/2", page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [3, 2, 1])
        self.assertTrue(result.stops_early)
        self.assertEqual(result.unread_bound.weight, 0)
        self.assertEqual(result.unread_bound.token_id, 4)

    def test_stops_at_the_first_page_that_proves_the_prefix(self):
        rng = random.Random(7)
        for _ in range(60):
            spec = {}
            token = 0
            for index in range(rng.randint(2, 3)):
                shard = {}
                for _ in range(rng.randint(1, 4)):
                    shard[token] = rng.choice([1, 1, 2, 3, 4])
                    token += 1
                spec[f"s{index}"] = shard
            p = Fraction(rng.choice([1, 2, 3, 5]), rng.choice([2, 3, 4, 5, 6]))
            if p > 1:
                continue
            _, recorder, coordinator = build(spec)
            result = coordinator.sample(1, p, "1/3", page_limit=rng.randint(1, 3))
            threshold = result.threshold
            pages = delivered_pages(recorder)
            index = first_provable_page(pages, [s.shard_id for s in recorder.table], threshold)
            self.assertIsNotNone(index)
            # The coordinator must have stopped at that very page...
            self.assertEqual(index, len(pages) - 1)
            # ...and must not have been able to stop one page earlier unless
            # that earlier page was itself the first provable one.
            if index > 0:
                before = first_provable_page(
                    pages[:index], [s.shard_id for s in recorder.table], threshold
                )
                self.assertIsNone(before)

    def test_no_page_fetch_after_stop(self):
        spec = {"a": {1: 4, 2: 1}, "b": {3: 4, 4: 1}}
        _, recorder, coordinator = build(spec)
        result = coordinator.sample(1, "1/2", "1/5", page_limit=1)
        self.assertEqual(len(recorder.pages), result.pages_fetched)
        # Every fetch call is either a delivered page or a recorded retry.
        self.assertEqual(len(recorder.calls), result.pages_fetched + result.retries)
        self.assertEqual(result.steps[-1].kind, "stop")
        # Proof is announced on exactly one page: the last one pulled.
        proven = [s for s in result.steps if s.kind == "page" and s.stop_proven_after]
        self.assertEqual(proven, [result.steps[-2]])
        page_steps = [s for s in result.steps if s.kind == "page"]
        self.assertTrue(all(not s.stop_proven_after for s in page_steps[:-1]))


class RetryTests(unittest.TestCase):
    def test_retry_reuses_same_offset_and_never_advances_twice(self):
        spec = {"a": {0: "5", 2: "3", 5: "2"}, "b": {1: "4", 3: "2"}}
        table, recorder, coordinator = build(spec)
        table["a"].fail_next(2, offset=1, message="connection reset")
        result = coordinator.sample(1, "3/4", "1/3", page_limit=1)

        reference = sample_centralized(flatten(spec), "3/4", "1/3")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.prefix_weight, reference["prefix_weight"])
        self.assertEqual(result.retries, 2)
        a_calls = [call for call in recorder.calls if call[0] == "a"]
        self.assertEqual([call[1] for call in a_calls], [0, 1, 1, 1])
        self.assertEqual(table["a"].served_offsets, [0, 1])

        retry_steps = [step for step in result.steps if step.kind == "retry"]
        self.assertEqual([step.offset for step in retry_steps], [1, 1])
        # Every retried offset is immediately followed by a page at that offset.
        for index, step in enumerate(result.steps):
            if step.kind == "retry":
                follow = result.steps[index + 1]
                if follow.kind == "retry":
                    self.assertEqual(follow.offset, step.offset)

    def test_received_entries_are_never_duplicated_after_retry(self):
        spec = {"a": {0: 9, 1: 8, 2: 7, 3: 6}, "b": {4: 5, 5: 4}}
        table, recorder, coordinator = build(spec)
        table["a"].fail_next(1, offset=2)
        table["b"].fail_next(1, offset=0)
        coordinator.sample(1, "1/2", "0", page_limit=1)
        tokens = [entry.token_id for page in recorder.pages for entry in page.entries]
        self.assertEqual(len(tokens), len(set(tokens)))

    def test_permanent_failure_is_reported_not_treated_as_empty(self):
        spec = {"a": {1: 1}, "b": {2: 1}}
        table, _, coordinator = build(spec)
        table["a"].fail_next(10_000, offset=0)
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")

    def test_retry_does_not_skip_a_page_between_shards(self):
        spec = {"a": {0: 5, 1: 4}, "b": {2: 3, 3: 2}}
        table, recorder, coordinator = build(spec)
        table["b"].fail_next(1, offset=1)
        result = coordinator.sample(1, "1", "0", page_limit=1)
        for shard_id in ("a", "b"):
            offsets = table[shard_id].served_offsets
            self.assertEqual(offsets, sorted(offsets))
            self.assertEqual(offsets, list(range(len(offsets))))
        self.assertEqual(result.selected_token, 0)


class VersionChangeTests(unittest.TestCase):
    def test_mixed_snapshot_is_discarded_on_version_bump(self):
        spec = {"a": {0: 10, 1: 9, 2: 8}, "b": {3: 7, 4: 6, 5: 5}}
        table = ShardTable(make_shards(spec))
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            page = table.fetch(shard_id, offset, limit, version)
            calls["n"] += 1
            if calls["n"] == 1:
                # Bump the whole vocabulary right after the first page.
                for shard in table:
                    shard.publish(version=2)
            return page

        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1/2", "0", page_limit=1
        )

        self.assertEqual(result.version, 2)
        self.assertEqual(result.restarts, 1)
        resets = [step for step in result.steps if step.kind == "reset"]
        self.assertEqual(len(resets), 1)
        self.assertEqual(resets[0].version, 2)
        self.assertIn("discard v1", resets[0].detail)
        reference = sample_centralized(flatten(spec), "1/2", "0")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.prefix_weight, reference["prefix_weight"])
        # Every page used for the v2 answer carries v2.
        reset_at = result.steps.index(resets[0])
        for step in result.steps[reset_at + 1 :]:
            if step.kind == "page":
                self.assertEqual(step.version, 2)
        self.assertEqual(result.total_weight, total_weight(spec))

    def test_new_version_weights_replace_old_ones(self):
        table = ShardTable(
            [
                Shard("a", {0: 100, 1: 1}, version=1),
                Shard("b", {2: 100, 3: 1}, version=1),
            ]
        )
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            page = table.fetch(shard_id, offset, limit, version)
            calls["n"] += 1
            if calls["n"] == 1:
                table["a"].publish({0: 1, 1: 1}, version=2)
                table["b"].publish({2: 1, 3: 1}, version=2)
            return page

        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1", "0", page_limit=1
        )
        self.assertEqual(result.version, 2)
        self.assertEqual(result.total_weight, 4)
        self.assertEqual([e.token_id for e in result.prefix], [0, 1, 2, 3])
        self.assertEqual(result.selected_token, 0)

    def test_retry_and_version_switch_on_the_same_beat(self):
        spec = {"a": {0: 6, 1: 4}, "b": {2: 6, 3: 4}}
        table = ShardTable(make_shards(spec))
        armed = {"done": False}

        def fetch(shard_id, offset, limit, version):
            if not armed["done"] and shard_id == "b" and version == 1:
                # First b attempt fails, then the table moves to v2 before the
                # retry: the retry and the version switch land on one beat.
                try:
                    return table.fetch(shard_id, offset, limit, version)
                except Exception:
                    armed["done"] = True
                    for shard in table:
                        shard.publish(version=2)
                    raise
            return table.fetch(shard_id, offset, limit, version)

        table["b"].fail_next(1, offset=0, message="lost response")
        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1/2", "0", page_limit=1
        )
        kinds = [step.kind for step in result.steps]
        self.assertIn("retry", kinds)
        self.assertIn("reset", kinds)
        self.assertLess(kinds.index("retry"), kinds.index("reset"))
        reset = result.steps[kinds.index("reset")]
        self.assertEqual(reset.version, 2)
        self.assertEqual(result.version, 2)
        # The reset re-reads from offset 0 on every shard.
        after = result.steps[kinds.index("reset") + 1 :]
        page_offsets = [(s.shard_id, s.offset) for s in after if s.kind == "page"]
        self.assertEqual(page_offsets[0], ("a", 0))
        self.assertEqual(page_offsets[1], ("b", 0))
        reference = sample_centralized(flatten(spec), "1/2", "0")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.prefix_weight, reference["prefix_weight"])

    def test_lagging_shard_waits_instead_of_serving_stale_pages(self):
        table = ShardTable(
            [Shard("a", {0: 5, 1: 1}, version=2), Shard("b", {2: 5, 3: 1}, version=2)]
        )
        lag = {"remaining": 2}
        true_page = table["b"].page

        def page(offset, limit, version=None):
            if lag["remaining"] > 0:
                lag["remaining"] -= 1
                raise StaleVersionError("b", version if version is not None else 2, 1)
            return true_page(offset, limit, version)

        table["b"].page = page
        result = NucleusCoordinator(table).sample(2, "1/2", "0", page_limit=1)
        self.assertEqual(result.version, 2)
        self.assertEqual(result.retries, 2)
        self.assertTrue(
            all(step.version != 1 for step in result.steps if step.kind == "page")
        )
        reference = sample_centralized({0: 5, 1: 1, 2: 5, 3: 1}, "1/2", "0")
        self.assertEqual(result.selected_token, reference["selected_token"])

    def test_restart_cursor_returns_to_zero(self):
        spec = {"a": {0: 4, 1: 3, 2: 2}, "b": {3: 4, 4: 3, 5: 2}}
        table = ShardTable(make_shards(spec))
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            calls["n"] += 1
            page = table.fetch(shard_id, offset, limit, version)
            if calls["n"] == 3:
                for shard in table:
                    shard.publish(version=2)
            return page

        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1", "0", page_limit=1
        )
        reset_index = next(
            i for i, step in enumerate(result.steps) if step.kind == "reset"
        )
        after = result.steps[reset_index + 1 :]
        self.assertEqual(after[0].kind, "page")
        self.assertEqual(after[0].offset, 0)
        self.assertEqual(after[0].version, 2)
        self.assertEqual(result.total_weight, total_weight(spec))


class CombinedBoundaryTests(unittest.TestCase):
    def test_tie_threshold_plus_same_beat_retry_and_version_switch(self):
        # Weight 3 is shared by tokens 2..5 across both shards; p=1/2 puts the
        # threshold (11/22 = 1/2) inside that tie.  The page that completes the
        # prefix is also the page where a retry and a version switch coincide.
        spec = {"a": {0: 5, 2: 3, 4: 3}, "b": {1: 5, 3: 3, 5: 3}}
        table = ShardTable(make_shards(spec))
        armed = {"done": False}

        def fetch(shard_id, offset, limit, version):
            if not armed["done"] and shard_id == "a" and offset == 1 and version == 1:
                try:
                    return table.fetch(shard_id, offset, limit, version)
                except Exception:
                    armed["done"] = True
                    for shard in table:
                        shard.publish(version=2)
                    raise
            return table.fetch(shard_id, offset, limit, version)

        table["a"].fail_next(1, offset=1, message="ambiguous delivery")
        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1/2", "0", page_limit=1
        )

        # Threshold sits inside the weight-3 group: prefix ends at token 2.
        self.assertEqual([e.token_id for e in result.prefix], [0, 1, 2])
        self.assertEqual(result.prefix_weight, 13)
        self.assertEqual(result.threshold, 11)
        self.assertEqual(result.selected_token, 0)

        # Same beat: retry then reset, and the cursor never advanced twice.
        kinds = [s.kind for s in result.steps]
        self.assertEqual(kinds.count("retry"), 1)
        self.assertEqual(kinds.count("reset"), 1)
        self.assertLess(kinds.index("retry"), kinds.index("reset"))
        retry = result.steps[kinds.index("retry")]
        self.assertEqual((retry.shard_id, retry.offset, retry.version), ("a", 1, 1))
        reset = result.steps[kinds.index("reset")]
        self.assertEqual(reset.version, 2)
        # After the reset, every shard is re-read from offset 0.
        after = result.steps[kinds.index("reset") + 1 :]
        first_two = [(s.shard_id, s.offset) for s in after if s.kind == "page"][:2]
        self.assertEqual(first_two, [("a", 0), ("b", 0)])

        # The frontmost unread bound is the smallest token still tied at 3.
        result_v2 = result
        self.assertEqual(result_v2.version, 2)
        self.assertEqual(result_v2.unread_bound.weight, 3)
        self.assertEqual(result_v2.unread_bound.token_id, 3)
        self.assertEqual(result_v2.unread_bound.shard_id, "b")

        reference = sample_centralized(flatten(spec), "1/2", "0")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.prefix_weight, reference["prefix_weight"])

    def test_tie_threshold_after_retry_without_version_switch(self):
        spec = {"a": {0: 5, 2: 3, 4: 3}, "b": {1: 5, 3: 3, 5: 3}}
        table = ShardTable(make_shards(spec))
        table["a"].fail_next(2, offset=1, message="timeout")
        result = NucleusCoordinator(table).sample(1, "1/2", "1/2", page_limit=1)
        self.assertEqual([e.token_id for e in result.prefix], [0, 1, 2])
        self.assertEqual(result.retries, 2)
        self.assertEqual(result.restarts, 0)
        # Two failed attempts and one success, all at offset 1.
        a_offsets = [s.offset for s in result.steps if s.shard_id == "a"]
        self.assertEqual(a_offsets[:4], [0, 1, 1, 1])
        self.assertEqual(result.steps[-1].kind, "stop")
        self.assertEqual(result.unread_bound.token_id, 3)
        reference = sample_centralized(flatten(spec), "1/2", "1/2")
        self.assertEqual(result.selected_token, reference["selected_token"])
        self.assertEqual(result.selected_interval, reference["selected_interval"])


class ProtocolValidationTests(unittest.TestCase):
    def make(self, pages):
        table = ShardTable([Shard("a", {0: 1}), Shard("b", {1: 1})])
        iterator = iter(pages)
        return NucleusCoordinator(table, fetch=lambda *args: next(iterator))

    def page(self, **overrides):
        base = dict(
            shard_id="a",
            version=1,
            offset=0,
            entries=(PageEntry(0, Fraction(1)),),
            total_entries=2,
            shard_weight=Fraction(2),
            returned_weight=Fraction(1),
            bound_weight=Fraction(1),
            bound_token=1,
            has_more=True,
        )
        base.update(overrides)
        return Page(**base)

    def test_wrong_offset_is_rejected(self):
        coordinator = self.make(
            [self.page(offset=1), self.page(shard_id="b", entries=(), total_entries=0,
                                            returned_weight=Fraction(0), bound_token=None,
                                            has_more=False, shard_weight=Fraction(0))]
        )
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")

    def test_non_monotone_page_listing_is_rejected(self):
        # Same weight, descending token ids: (2, 4) then (2, 3).
        bad = self.page(
            entries=(PageEntry(4, Fraction(2)), PageEntry(3, Fraction(2))),
            total_entries=3,
            returned_weight=Fraction(4),
            shard_weight=Fraction(4),
            bound_weight=Fraction(2),
            bound_token=9,
        )
        coordinator = self.make([bad])
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")

    def test_bound_with_no_unread_entries_is_rejected(self):
        bad = self.page(
            total_entries=1,
            bound_weight=Fraction(0),
            bound_token=5,
            has_more=False,
        )
        coordinator = self.make([bad])
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")

    def test_returned_weight_mismatch_is_rejected(self):
        bad = self.page(returned_weight=Fraction(3))
        coordinator = self.make([bad])
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")

    def test_duplicate_token_across_shards_is_rejected(self):
        first = self.page(entries=(PageEntry(0, Fraction(1)),))
        second = self.page(
            shard_id="b",
            entries=(PageEntry(0, Fraction(1)),),
            total_entries=2,
            shard_weight=Fraction(2),
            returned_weight=Fraction(1),
            bound_weight=Fraction(1),
            bound_token=1,
        )
        coordinator = self.make([first, second])
        with self.assertRaises(ProtocolError):
            coordinator.sample(1, "1/2", "0")


class InputValidationTests(unittest.TestCase):
    def setUp(self):
        self.coordinator = NucleusCoordinator(
            ShardTable(make_shards({"a": {0: 1}}))
        )

    def test_probability_bounds(self):
        for p in ("0", "-1/2", "3/2"):
            with self.assertRaises(InvalidRequestError):
                self.coordinator.sample(1, p, "0")

    def test_random_value_bounds(self):
        for r in ("-1/100", "1", "3/2"):
            with self.assertRaises(InvalidRequestError):
                self.coordinator.sample(1, "1/2", r)

    def test_floats_are_rejected(self):
        with self.assertRaises(TypeError):
            self.coordinator.sample(1, 0.5, "0")
        with self.assertRaises(TypeError):
            self.coordinator.sample(1, "1/2", 0.5)

    def test_bad_page_limit(self):
        with self.assertRaises(InvalidRequestError):
            self.coordinator.sample(1, "1/2", "0", page_limit=0)

    def test_bad_version(self):
        with self.assertRaises(InvalidRequestError):
            self.coordinator.sample(-1, "1/2", "0")
        with self.assertRaises(TypeError):
            self.coordinator.sample("1", "1/2", "0")


class TraceTests(unittest.TestCase):
    def test_trace_is_monotone_and_ends_with_stop(self):
        spec = {"a": {0: 9, 2: 5, 4: 1}, "b": {1: 8, 3: 4}}
        _, recorder, coordinator = build(spec)
        result = coordinator.sample(1, "1/2", "1/7", page_limit=1)
        offsets: dict[str, list[int]] = {"a": [], "b": []}
        for step in result.steps:
            self.assertIn(step.kind, {"page", "retry", "reset", "stop"})
            if step.kind == "page":
                offsets[step.shard_id].append(step.offset)
                self.assertEqual(step.next_offset, step.offset + step.page_entries)
        for shard_id, values in offsets.items():
            self.assertEqual(values, list(range(len(values))))
        self.assertEqual(result.steps[-1].kind, "stop")
        self.assertTrue(result.steps[-1].stop_proven_after)
        self.assertEqual(result.pages_fetched, sum(1 for s in result.steps if s.kind == "page"))

    def test_result_json_round_trips_through_public_fields(self):
        _, _, coordinator = build({"a": {0: 2, 1: 1}, "b": {2: 3}})
        result = coordinator.sample(1, "2/3", "1/2", page_limit=1)
        payload = result.to_json()
        self.assertEqual(payload["selected_token"], result.selected_token)
        self.assertEqual(payload["total_weight"], "6/1")
        self.assertEqual(len(payload["steps"]), len(result.steps))
        self.assertEqual(payload["unread_bound"]["token_id"], result.unread_bound.token_id)

    def test_no_page_after_proof_even_with_retries_and_bumps(self):
        spec = {"a": {0: 9, 1: 7, 2: 5}, "b": {3: 8, 4: 6, 5: 4}}
        table = ShardTable(make_shards(spec))
        recorder = RecordingFetch(table)
        calls = {"n": 0}

        def fetch(shard_id, offset, limit, version):
            page = recorder(shard_id, offset, limit, version)
            calls["n"] += 1
            if calls["n"] == 2:
                for shard in table:
                    shard.publish(version=2)
            return page

        table["a"].fail_next(1, offset=0)
        result = NucleusCoordinator(table, fetch=fetch).sample(
            1, "1/2", "0", page_limit=1
        )
        page_steps = [s for s in result.steps if s.kind == "page"]
        proven = [s for s in page_steps if s.stop_proven_after]
        self.assertEqual(len(proven), 1)
        self.assertIs(proven[0], page_steps[-1])
        # Exactly one retry, immediately before the second page attempt.
        self.assertEqual(result.retries, 1)
        self.assertLess(
            [s.kind for s in result.steps].index("retry"),
            [s.step for s in page_steps if s.offset == 0][-1],
        )

    def test_render_trace_mentions_stop_bound(self):
        _, _, coordinator = build({"a": {0: 2}, "b": {1: 1, 2: 1}})
        result = coordinator.sample(1, "1/2", "0", page_limit=1)
        text = result.render_trace()
        self.assertIn("stop:", text)
        self.assertIn("frontmost unread bound", text)


if __name__ == "__main__":
    unittest.main()
