"""Batching behaviour: peer groups cut across batches, partition tails."""

from __future__ import annotations

import unittest

from window_groups import (
    GroupFrameSpec,
    GroupsWindowOperator,
    WindowError,
    compare_outputs,
    iter_sorted_chunks,
    reference_window,
    run_batches,
)

from _fixtures import ONE_ROW_THEN_PAIR_SIZES, peer_across_three_batches, row


class ThreeBatchPeerGroupTests(unittest.TestCase):
    """A peer group spread over three batches, lookahead ending at partition tail.

    Rows: p1 has groups {5:[1,2,3]}, {9:[4,5]}, {12:[6,7]}; p2 {3:[8,9]}, {5:[10]}.
    The batch sizes 1,1,1,... cut the key-5 group after rows 1 and 2, so the
    group is only complete in the third batch.  ``following_groups=2`` means
    even the last p1 group is inside the first group's frame, so nothing can be
    published until the partition ends at the p2 switch.
    """

    def setUp(self) -> None:
        self.rows = peer_across_three_batches()
        self.batches = list(iter_sorted_chunks(self.rows, ONE_ROW_THEN_PAIR_SIZES))
        self.p1_batch_count = sum(1 for b in self.batches if b["partition"] == "p1")
        self.spec = GroupFrameSpec(preceding_groups=0, following_groups=2,
                                   aggregates=("sum", "count", "min"))

    def test_batches_are_small_and_cut_inside_the_group(self) -> None:
        sizes = [len(batch["rows"]) for batch in self.batches]
        # Cycle restarts per partition: p1 = 1,1,1,1,2,1 and p2 = 1,1,1.
        self.assertEqual(sizes, [1, 1, 1, 1, 2, 1, 1, 1, 1])
        # The key-5 peer group (rows 1,2,3) is spread over batches 0, 1 and 2.
        carriers = [b for b in self.batches if any(r["order_key"] == 5
                                                   and r["partition"] == "p1"
                                                   for r in b["rows"])]
        self.assertEqual(len(carriers), 3)
        self.assertEqual([[r["row_id"] for r in b["rows"]] for b in carriers],
                         [[1], [2], [3]])
        # Batch 4 holds the tail of key 9 together with the first key-12 row.
        self.assertEqual([(r["order_key"], r["row_id"]) for r in self.batches[4]["rows"]],
                         [(9, 5), (12, 6)])
        self.assertTrue(all(batch["partition"] == "p1" for batch in self.batches[:6]))
        self.assertEqual(self.batches[6]["partition"], "p2")

    def test_nothing_published_while_lookahead_unfinished(self) -> None:
        op = GroupsWindowOperator(self.spec)
        published = []
        for index, batch in enumerate(self.batches):
            out = op.push_batch(batch)
            published.extend(out)
            if index < self.p1_batch_count - 1:
                self.assertEqual(out, [], "batch %d published early: %r" % (index, out))
            self.assertEqual(op.partition, batch["partition"])
        self.assertTrue(published)  # the p2 switch flushed p1
        self.assertEqual({output.partition for output in published[:7]}, {"p1"})
        published.extend(op.finish())
        self.assertEqual({output.partition for output in published}, {"p1", "p2"})

    def test_partition_switch_publishes_previous_tail(self) -> None:
        op = GroupsWindowOperator(self.spec)
        for batch in self.batches[:self.p1_batch_count]:
            self.assertEqual(op.push_batch(batch), [])
        switched = op.push_batch(self.batches[self.p1_batch_count])  # first p2 batch
        self.assertEqual([o.row_id for o in switched], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(op.partition, "p2")
        # p1's group 1 reached group 2 (the partition tail) and was clamped.
        row1 = switched[0]
        self.assertEqual(row1.frame, ((0, 1), (0, 2), (0, 3), (1, 4), (1, 5),
                                      (2, 6), (2, 7)))
        self.assertEqual(row1.aggregates, {"sum": 20, "count": 5, "min": -1})

    def test_matches_whole_partition_reference(self) -> None:
        actual = run_batches(self.spec, self.batches)
        expected = reference_window(self.spec, self.rows)
        self.assertEqual(compare_outputs(actual, expected), [])
        self.assertEqual([o.row_id for o in actual], [r["row_id"] for r in self.rows])

    def test_tied_keys_inside_one_batch_are_one_group(self) -> None:
        rows = [row("q", 1, 1, 2), row("q", 1, 2, 3), row("q", 1, 3, 4)]
        spec = GroupFrameSpec(preceding_groups=0, following_groups=0)
        outputs = run_batches(spec, list(iter_sorted_chunks(rows, [3])))
        self.assertEqual({o.group_index for o in outputs}, {0})
        self.assertEqual({o.aggregates["sum"] for o in outputs}, {9})


class BatchValidationTests(unittest.TestCase):
    def test_unsorted_rows_rejected(self) -> None:
        rows = [row("q", 5, 1, 1), row("q", 3, 2, 1)]
        with self.assertRaises(WindowError):
            list(iter_sorted_chunks(rows, [1]))

    def test_non_contiguous_partitions_rejected(self) -> None:
        rows = [row("q", 1, 1, 1), row("r", 1, 2, 1), row("q", 2, 3, 1)]
        with self.assertRaises(WindowError):
            list(iter_sorted_chunks(rows, [1]))

    def test_operator_rejects_unsorted_push(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.start_partition("q")
        op.push(row("q", 2, 1, 1))
        with self.assertRaises(WindowError):
            op.push(row("q", 1, 2, 1))

    def test_batch_must_not_mix_partitions(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        with self.assertRaises(WindowError):
            op.push_batch({"partition": "q", "rows": [row("q", 1, 1, 1),
                                                       row("r", 1, 2, 1)]})

    def test_bad_batch_shape(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        with self.assertRaises(WindowError):
            op.push_batch({"rows": []})
        with self.assertRaises(WindowError):
            op.push_batch({"partition": "q", "rows": {"not": "a list"}})

    def test_non_numeric_value_rejected(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.start_partition("q")
        with self.assertRaises(WindowError):
            op.push(row("q", 1, 1, "boom"))
        with self.assertRaises(WindowError):
            op.push(row("q", 1, 2, True))

    def test_duplicate_row_id_rejected(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.start_partition("q")
        op.push(row("q", 1, 1, 1))
        with self.assertRaises(WindowError):
            op.push(row("q", 1, 1, 2))

    def test_chunk_sizes_validated(self) -> None:
        for bad in ([], [0], [-2], [1.5]):
            with self.assertRaises(WindowError):
                list(iter_sorted_chunks([], bad))

    def test_partition_mismatch_inside_batch_rejected(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.start_partition("q")
        with self.assertRaises(WindowError):
            op.push(row("other", 1, 1, 1))

    def test_start_partition_twice_rejected(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        op.start_partition("q")
        with self.assertRaises(WindowError):
            op.start_partition("r")

    def test_finish_is_idempotent(self) -> None:
        op = GroupsWindowOperator(GroupFrameSpec())
        self.assertEqual(op.finish(), [])
        op.push_batch({"partition": "q", "rows": [row("q", 1, 1, 2)]})
        self.assertEqual(len(op.finish()), 1)
        self.assertEqual(op.finish(), [])


if __name__ == "__main__":
    unittest.main()
