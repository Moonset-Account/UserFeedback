"""Edge cases: empty partitions, single rows, and always-open tail handling."""

from __future__ import annotations

import unittest

from window_groups import (
    CURRENT_ROW,
    GroupFrameSpec,
    GroupsWindowOperator,
    reference_window,
    run_batches,
)


def row(partition, key, rid, value=None):
    return {"partition": partition, "order_key": key, "row_id": rid, "value": value}


class EdgeCaseTests(unittest.TestCase):
    def test_empty_batch_is_a_noop(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        self.assertEqual(op.push_batch({"partition": "p", "rows": []}), [])
        self.assertEqual(op.partition, "p")
        self.assertTrue(op.partition_open)
        self.assertEqual(op.finish(), [])

    def test_single_row_partition(self) -> None:
        spec = GroupFrameSpec(preceding_groups=2, following_groups=2)
        rows = [row("p", 1, 1, 42)]
        out = run_batches(spec, [{"partition": "p", "rows": rows}])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].frame, ((0, 1),))
        self.assertEqual(out[0].aggregates, {"sum": 42, "count": 1, "min": 42})

    def test_all_values_null(self) -> None:
        spec = GroupFrameSpec(following_groups=1)
        rows = [row("p", 1, 1), row("p", 2, 2)]
        out = run_batches(spec, [{"partition": "p", "rows": rows}])
        for output in out:
            self.assertEqual(output.aggregates, {"sum": None, "count": 0, "min": None})

    def test_current_row_exclusion_on_null_only_group(self) -> None:
        spec = GroupFrameSpec(exclusion=CURRENT_ROW)
        rows = [row("p", 1, 1), row("p", 1, 2)]
        out = run_batches(spec, [{"partition": "p", "rows": rows}])
        for output in out:
            self.assertEqual(output.aggregates["count"], 0)
            self.assertIsNone(output.aggregates["min"])

    def test_many_empty_then_real_partition(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.push_batch({"partition": "a", "rows": []})
        out = op.push_batch({"partition": "b", "rows": [row("b", 1, 1, 5)]})
        # Switching from an empty open partition to b publishes nothing for a.
        self.assertEqual(out, [])
        out = op.finish()
        self.assertEqual([o.row_id for o in out], [1])

    def test_negative_and_float_values(self) -> None:
        spec = GroupFrameSpec(following_groups=0)
        rows = [row("p", 1, 1, -2.5), row("p", 1, 2, 1.5), row("p", 2, 3, -10)]
        out = run_batches(spec, [{"partition": "p", "rows": rows}])
        self.assertEqual(out[0].aggregates, {"sum": -1.0, "count": 2, "min": -2.5})
        self.assertEqual(out[2].aggregates, {"sum": -10, "count": 1, "min": -10})

    def test_large_offset_clamped_at_both_edges(self) -> None:
        spec = GroupFrameSpec(preceding_groups=100, following_groups=100)
        rows = [row("p", 1, 1, 1), row("p", 2, 2, 2), row("p", 3, 3, 3)]
        out = run_batches(spec, [{"partition": "p", "rows": rows}])
        for output in out:
            self.assertEqual(output.aggregates, {"sum": 6, "count": 3, "min": 1})

    def test_finish_required_for_last_partition(self) -> None:
        """Without finish(), tail-lookahead rows of the final partition stay open."""
        spec = GroupFrameSpec(following_groups=1)
        op = GroupsWindowOperator(spec)
        batches = [{"partition": "p", "rows": [row("p", 1, 1, 1),
                                              row("p", 2, 2, 2)]}]
        published = []
        for batch in batches:
            published.extend(op.push_batch(batch))
        self.assertEqual([o.row_id for o in published], [])  # group 1 could still extend
        published.extend(op.finish())
        self.assertEqual([o.row_id for o in published], [1, 2])
        self.assertEqual(published[0].aggregates["sum"], 3)


if __name__ == "__main__":
    unittest.main()
