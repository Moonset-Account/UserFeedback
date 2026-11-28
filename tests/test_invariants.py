"""Invariants around state retention, boundaries and replay safety."""

from __future__ import annotations

import json
import unittest

from window_groups import (
    GroupFrameSpec,
    GroupsWindowOperator,
    WindowError,
    reference_window,
    run_batches,
)

from _fixtures import peer_across_three_batches, row


class RetentionTests(unittest.TestCase):
    def test_dropped_groups_cannot_break_lookback(self) -> None:
        """A long run with a small lookback must drop old groups but stay exact."""
        rows = []
        rid = 0
        for group in range(60):
            for _ in range(2):
                rid += 1
                rows.append(row("p", group, rid, group - 20))
        spec = GroupFrameSpec(preceding_groups=1, following_groups=1)
        op = GroupsWindowOperator(spec)
        actual = []
        for index in range(0, len(rows), 3):
            actual.extend(op.push_batch({"partition": "p", "rows": rows[index:index + 3]}))
            # Only a bounded suffix of groups stays resident.
            self.assertLessEqual(len(op._groups), 6)
        actual.extend(op.finish())
        expected = reference_window(spec, rows)
        self.assertEqual(len(actual), len(expected))
        for got, want in zip(actual, expected):
            self.assertEqual(got.aggregates, want.aggregates)

    def test_frame_membership_is_full_groups(self) -> None:
        rows = peer_across_three_batches()
        spec = GroupFrameSpec(preceding_groups=0, following_groups=0)
        outputs = run_batches(spec, [{"partition": "p1", "rows": rows[:7]},
                                     {"partition": "p2", "rows": rows[7:]}])
        for output in outputs:
            groups = {group for group, _ in output.frame}
            self.assertEqual(groups, {output.group_index})
            expected_ids = [r["row_id"] for r in rows
                            if r["order_key"] == output.order_key
                            and r["partition"] == output.partition]
            self.assertEqual([rid for _g, rid in output.frame], expected_ids)

    def test_group_completion_only_marks_previous_group(self) -> None:
        rows = [row("p", 1, 1, 1), row("p", 1, 2, 1), row("p", 2, 3, 1)]
        op = GroupsWindowOperator(GroupFrameSpec(following_groups=1))
        op.push_batch({"partition": "p", "rows": rows[:2]})
        self.assertFalse(op._groups[0].complete)
        op.push(rows[2])
        self.assertTrue(op._groups[0].complete)
        self.assertFalse(op._groups[1].complete)
        out = op.finish()
        self.assertEqual([o.row_id for o in out], [1, 2, 3])


class ReplaySafetyTests(unittest.TestCase):
    def test_restored_operator_still_rejects_duplicates(self) -> None:
        rows = peer_across_three_batches()
        spec = GroupFrameSpec(following_groups=2)
        op = GroupsWindowOperator(spec)
        op.push_batch({"partition": "p1", "rows": rows[:2]})
        restored = GroupsWindowOperator.restore(json.loads(op.checkpoint_json()))
        restored.push(rows[2])
        with self.assertRaises(WindowError):
            restored.push(rows[2])

    def test_restored_operator_rejects_out_of_order_row(self) -> None:
        rows = peer_across_three_batches()
        op = GroupsWindowOperator(GroupFrameSpec(following_groups=1))
        op.push_batch({"partition": "p1", "rows": rows[:5]})  # key 5 and 9
        restored = GroupsWindowOperator.restore(json.loads(op.checkpoint_json()))
        with self.assertRaises(WindowError):
            restored.push(row("p1", 4, 99, 1))

    def test_replay_from_partition_close_is_stable(self) -> None:
        rows = peer_across_three_batches()
        spec = GroupFrameSpec(preceding_groups=1, following_groups=2)
        op = GroupsWindowOperator(spec)
        first = op.push_batch({"partition": "p1", "rows": rows[:7]})
        first.extend(op.end_partition())
        restored = GroupsWindowOperator.restore(json.loads(op.checkpoint_json()))
        self.assertFalse(restored.partition_open)
        second = restored.push_batch({"partition": "p2", "rows": rows[7:]})
        second.extend(restored.finish())
        combined = first + second
        expected = reference_window(spec, rows)
        for got, want in zip(combined, expected):
            self.assertEqual(got.row_id, want.row_id)
            self.assertEqual(got.aggregates, want.aggregates)


if __name__ == "__main__":
    unittest.main()
