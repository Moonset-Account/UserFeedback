"""Randomised cross-check: batched operator vs whole-partition reference.

A fixed seed keeps the test deterministic; each case draws random partitions,
random peer groups (including groups that straddle batch cuts), NULLs and
negatives, and random frame/exclusion settings.  A checkpoint is taken at a
random batch boundary and the remainder is replayed from a JSON round trip.
"""

from __future__ import annotations

import json
import random
import unittest

from window_groups import (
    EXCLUSIONS,
    GroupFrameSpec,
    GroupsWindowOperator,
    compare_outputs,
    digest_outputs,
    iter_sorted_chunks,
    reference_window,
)

SEEDS = range(40)


def make_rows(rng: random.Random):
    rows = []
    rid = 0
    for p in range(rng.randint(1, 3)):
        partition = "part-%d" % p
        n_groups = rng.randint(1, 6)
        key = rng.randint(0, 3)
        for _ in range(n_groups):
            for _ in range(rng.randint(1, 4)):
                rid += 1
                value = rng.choice([None, rng.randint(-9, 9), rng.randint(-3, 3)])
                rows.append({"partition": partition, "order_key": key,
                             "row_id": rid, "value": value})
            key += rng.randint(1, 3)
    return rows


def make_sizes(rng: random.Random):
    return [rng.randint(1, 4) for _ in range(rng.randint(1, 4))]


class RandomisedAgreementTests(unittest.TestCase):
    def test_random_cases(self) -> None:
        for seed in SEEDS:
            rng = random.Random(seed)
            rows = make_rows(rng)
            sizes = make_sizes(rng)
            spec = GroupFrameSpec(
                preceding_groups=rng.randint(0, 3),
                following_groups=rng.randint(0, 3),
                exclusion=rng.choice(EXCLUSIONS),
                aggregates=("sum", "count", "min"),
            )
            batches = list(iter_sorted_chunks(rows, sizes))
            self.assertEqual(sum(len(b["rows"]) for b in batches), len(rows))
            for batch in batches:
                self.assertEqual({r["partition"] for r in batch["rows"]},
                                 {batch["partition"]})
            expected = reference_window(spec, rows)

            # Uninterrupted run.
            op = GroupsWindowOperator(spec)
            actual = []
            for batch in batches:
                actual.extend(op.push_batch(batch))
            actual.extend(op.finish())
            self.assertEqual(compare_outputs(actual, expected), [],
                             "seed=%d sizes=%r spec=%r" % (seed, sizes, spec))

            # Checkpoint at a random boundary, serialise, restore, replay.
            cut = rng.randint(0, len(batches))
            op = GroupsWindowOperator(spec)
            before = []
            for batch in batches[:cut]:
                before.extend(op.push_batch(batch))
            text = op.checkpoint_json()
            restored = GroupsWindowOperator.restore(json.loads(text))
            after = []
            for batch in batches[cut:]:
                after.extend(restored.push_batch(batch))
            after.extend(restored.finish())
            replayed = before + after
            self.assertEqual(compare_outputs(replayed, expected), [],
                             "replay seed=%d cut=%d" % (seed, cut))
            self.assertEqual(len(replayed), len(rows))
            self.assertEqual(len({o.row_id for o in replayed}), len(rows))
            self.assertEqual(restored.published_boundary["digest"],
                             digest_outputs(replayed))

    def test_single_group_partitions_clamp(self) -> None:
        rng = random.Random(1234)
        rows = []
        rid = 0
        for p in range(4):
            for _ in range(rng.randint(1, 3)):
                rid += 1
                rows.append({"partition": p, "order_key": 7, "row_id": rid,
                             "value": rng.randint(-5, 5)})
        spec = GroupFrameSpec(preceding_groups=5, following_groups=5)
        actual = []
        op = GroupsWindowOperator(spec)
        for batch in iter_sorted_chunks(rows, [2]):
            actual.extend(op.push_batch(batch))
        actual.extend(op.finish())
        self.assertEqual(compare_outputs(actual, reference_window(spec, rows)), [])
        for output in actual:
            self.assertEqual({group for group, _ in output.frame}, {0})


if __name__ == "__main__":
    unittest.main()
