"""Checkpoint / serialise / restore / replay behaviour."""

from __future__ import annotations

import json
import unittest

from window_groups import (
    CHECKPOINT_VERSION,
    GroupFrameSpec,
    GroupsWindowOperator,
    WindowError,
    compare_outputs,
    digest_outputs,
    iter_sorted_chunks,
    reference_window,
    run_batches,
    run_with_checkpoint,
)

from _fixtures import ONE_ROW_THEN_PAIR_SIZES, peer_across_three_batches


def checkpoints_at_every_boundary(testcase, spec, batches, rows):
    """Checkpoint after every batch, restore, and compare against reference."""
    expected = reference_window(spec, rows)
    for cut in range(len(batches) + 1):
        op = GroupsWindowOperator(spec)
        before = []
        for batch in batches[:cut]:
            before.extend(op.push_batch(batch))
        payload = json.loads(op.checkpoint_json())
        restored = GroupsWindowOperator.restore(payload)
        # Restoring must reproduce the published boundary exactly.
        testcase.assertEqual(restored.published_boundary, op.published_boundary)
        testcase.assertEqual(restored.pending_candidates, op.pending_candidates)
        after = []
        for batch in batches[cut:]:
            after.extend(restored.push_batch(batch))
        after.extend(restored.finish())
        actual = before + after
        testcase.assertEqual(compare_outputs(actual, expected), [],
                             "mismatch when checkpointing after batch %d" % (cut,))
        # No row may be published twice.
        testcase.assertEqual(len(actual), len(rows))
        testcase.assertEqual(len({o.row_id for o in actual}), len(rows))
    return True


class CheckpointReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = peer_across_three_batches()
        self.batches = list(iter_sorted_chunks(self.rows, ONE_ROW_THEN_PAIR_SIZES))

    def test_checkpoint_at_every_boundary_three_batch_group(self) -> None:
        spec = GroupFrameSpec(preceding_groups=1, following_groups=2)
        self.assertTrue(checkpoints_at_every_boundary(self, spec, self.batches, self.rows))

    def test_checkpoint_inside_peer_group_keeps_candidates(self) -> None:
        spec = GroupFrameSpec(following_groups=2, aggregates=("sum", "count", "min"))
        op = GroupsWindowOperator(spec)
        for batch in self.batches[:2]:  # two of the three key-5 rows
            out = op.push_batch(batch)
            self.assertEqual(out, [])
        self.assertEqual(op.partition, "p1")
        payload = op.checkpoint()
        pending = payload["pending"]
        self.assertEqual([p["row_id"] for p in pending], [1, 2])
        # Both pending rows see the key-5 group so far: values 2 and NULL.
        self.assertEqual([p["frame_sum"] for p in pending], [2, 2])
        self.assertEqual([p["frame_count"] for p in pending], [1, 1])
        self.assertEqual([p["frame_min"] for p in pending], [[2], [2]])
        restored = GroupsWindowOperator.restore(json.loads(json.dumps(payload)))
        rest = []
        for batch in self.batches[2:]:
            rest.extend(restored.push_batch(batch))
        rest.extend(restored.finish())
        expected = reference_window(spec, self.rows)
        self.assertEqual(compare_outputs(rest, expected), [])

    def test_partition_switch_checkpointed(self) -> None:
        spec = GroupFrameSpec(following_groups=1)
        p1_batches = [b for b in self.batches if b["partition"] == "p1"]
        op = GroupsWindowOperator(spec)
        first = []
        for batch in p1_batches:
            first.extend(op.push_batch(batch))
        payload = json.loads(op.checkpoint_json())
        restored = GroupsWindowOperator.restore(payload)
        self.assertTrue(restored.partition_open)
        self.assertEqual(restored.partition, "p1")
        second = []
        for batch in self.batches:
            if batch["partition"] == "p2":
                second.extend(restored.push_batch(batch))
        second.extend(restored.finish())
        actual = first + second
        self.assertEqual(compare_outputs(actual, reference_window(spec, self.rows)), [])

    def test_finish_then_checkpoint_then_next_partition(self) -> None:
        spec = GroupFrameSpec()
        op = GroupsWindowOperator(spec)
        op.push_batch({"partition": "p1", "rows": [
            {"partition": "p1", "order_key": 1, "row_id": 1, "value": 3}]})
        out = op.end_partition()
        payload = json.loads(op.checkpoint_json())
        restored = GroupsWindowOperator.restore(payload)
        self.assertFalse(restored.partition_open)
        more = restored.push_batch({"partition": "p2", "rows": [
            {"partition": "p2", "order_key": 2, "row_id": 2, "value": 7}]})
        more.extend(restored.finish())
        self.assertEqual([o.row_id for o in out + more], [1, 2])
        self.assertEqual(more[0].aggregates["sum"], 7)

    def test_published_boundary_survives_round_trip(self) -> None:
        spec = GroupFrameSpec(following_groups=0)
        op = GroupsWindowOperator(spec)
        # Batches 0-2 only open the key-5 group, so nothing is published.
        for batch in self.batches[:3]:
            self.assertEqual(op.push_batch(batch), [])
        # The first key-9 row closes the key-5 group, publishing rows 1-3.
        outputs = op.push_batch(self.batches[3])
        self.assertEqual([o.row_id for o in outputs], [1, 2, 3])
        payload = op.checkpoint()
        restored = GroupsWindowOperator.restore(json.loads(json.dumps(payload)))
        self.assertEqual(restored.published_boundary["count"], len(outputs))
        self.assertEqual(restored.published_boundary["digest"],
                         digest_outputs(outputs))
        self.assertEqual(restored.published_boundary["last"]["row_id"], 3)

    def test_checkpoint_is_json_serialisable(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec(following_groups=1))
        op.push_batch(self.batches[0])
        payload = op.checkpoint()
        text = op.checkpoint_json()
        self.assertEqual(json.loads(text), payload)
        self.assertEqual(payload["version"], CHECKPOINT_VERSION)

    def test_shrunk_checkpoint_keeps_boundaries(self) -> None:
        spec = GroupFrameSpec(preceding_groups=1, following_groups=2)
        op = GroupsWindowOperator(spec)
        for batch in self.batches[:3]:
            op.push_batch(batch)
        payload = json.loads(op.checkpoint_json())
        self.assertEqual([g["key"] for g in payload["groups"]], [5])
        self.assertEqual(payload["groups"][0]["row_ids"], [1, 2, 3])
        self.assertEqual(payload["groups"][0]["complete"], False)


class CheckpointValidationTests(unittest.TestCase):
    def test_bad_version(self) -> None:
        with self.assertRaises(WindowError):
            GroupsWindowOperator.restore({"version": 999})

    def test_bad_payload_types(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.push_batch({"partition": "p", "rows": [
            {"partition": "p", "order_key": 1, "row_id": 1, "value": 1}]})
        payload = op.checkpoint()
        broken = dict(payload)
        broken["spec"] = {"broken": True}
        with self.assertRaises(WindowError):
            GroupsWindowOperator.restore(broken)
        broken = dict(payload)
        broken["partition_open"] = False
        with self.assertRaises(WindowError):
            GroupsWindowOperator.restore(broken)  # state left for a closed partition

    def test_fingerprint_changes_with_input(self) -> None:
        spec = GroupFrameSpec(following_groups=1)
        rows = peer_across_three_batches()
        first = [b for b in iter_sorted_chunks(rows, [1])]
        op1 = GroupsWindowOperator(spec)
        op2 = GroupsWindowOperator(spec)
        op1.push_batch(first[0])
        op2.push_batch(first[0])
        op2.push_batch(first[1])
        self.assertNotEqual(op1.fingerprint(), op2.fingerprint())


class RunWithCheckpointHelperTests(unittest.TestCase):
    def test_helper_matches_uninterrupted_run(self) -> None:
        rows = peer_across_three_batches()
        batches = list(iter_sorted_chunks(rows, ONE_ROW_THEN_PAIR_SIZES))
        spec = GroupFrameSpec(preceding_groups=1, following_groups=2,
                              exclusion="TIES")
        baseline = run_batches(spec, list(iter_sorted_chunks(rows, [2])))
        for cut in range(len(batches) + 1):
            result = run_with_checkpoint(spec, batches, cut)
            self.assertEqual(compare_outputs(result["all"], baseline), [])
            self.assertEqual(result["digest"],
                             digest_outputs(result["all"]))
            self.assertEqual(result["before"], result["all"][:len(result["before"])])

    def test_helper_validates_cut(self) -> None:
        with self.assertRaises(WindowError):
            run_with_checkpoint(GroupFrameSpec(), [], 1)


if __name__ == "__main__":
    unittest.main()
