"""Aggregate semantics: sum/count/min over GROUPS frames and exclusions."""

from __future__ import annotations

import unittest

from window_groups import (
    CURRENT_ROW,
    EXCLUSIONS,
    GROUP,
    NO_OTHERS,
    TIES,
    GroupFrameSpec,
    OrderedMultiset,
    WindowError,
    iter_sorted_chunks,
    reference_window,
    run_batches,
)

from _fixtures import mixed_partition_rows, peer_across_three_batches


class OrderedMultisetTests(unittest.TestCase):
    def test_add_discard_duplicates_and_min(self) -> None:
        bag = OrderedMultiset()
        for value in (4, 1, 4, 2, None):
            if value is not None:
                bag.add(value)
        self.assertEqual(len(bag), 4)
        self.assertEqual(bag.peek_min(), 1)
        bag.discard(1)
        self.assertEqual(bag.peek_min(), 2)
        bag.discard(4)
        self.assertEqual(bag.peek_min(), 2)
        bag.discard(4)
        self.assertEqual(bag.peek_min(), 2)
        self.assertEqual(bag.snapshot(), [2])
        bag.discard(2)
        self.assertFalse(bag)
        self.assertEqual(len(bag), 0)

    def test_withdraw_missing_value_is_rejected(self) -> None:
        bag = OrderedMultiset.from_values([3, 3])
        bag.discard(3)
        with self.assertRaises(WindowError):
            bag.discard(3)
            bag.discard(3)
        with self.assertRaises(WindowError):
            OrderedMultiset().peek_min()

    def test_copy_is_independent(self) -> None:
        bag = OrderedMultiset.from_values([5, 1, 9])
        clone = bag.copy()
        clone.discard(1)
        self.assertEqual(bag.peek_min(), 1)
        self.assertEqual(clone.peek_min(), 5)


class FrameSemanticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = peer_across_three_batches()

    def run_spec(self, spec: GroupFrameSpec):
        return run_batches(spec, list(iter_sorted_chunks(self.rows, [1])))

    def test_whole_peer_group_in_frame(self) -> None:
        spec = GroupFrameSpec(aggregates=("sum", "count", "min"))
        outputs = self.run_spec(spec)
        first = outputs[0]
        # Key-5 peers are rows 1, 2, 3; row 2 is NULL, so count is 2.
        self.assertEqual(first.group_index, 0)
        self.assertEqual(first.frame, ((0, 1), (0, 2), (0, 3)))
        self.assertEqual(first.aggregates, {"sum": 6, "count": 2, "min": 2})

    def test_null_value_peer_ignored(self) -> None:
        spec = GroupFrameSpec(aggregates=("sum", "count", "min"))
        outputs = self.run_spec(spec)
        null_row = [o for o in outputs if o.row_id == 6][0]
        # Row 6 is NULL but shares its group with row 7 (value 5).
        self.assertEqual(null_row.frame, ((2, 6), (2, 7)))
        self.assertEqual(null_row.aggregates, {"sum": 5, "count": 1, "min": 5})

    def test_following_groups_include_next_peers(self) -> None:
        spec = GroupFrameSpec(following_groups=1, aggregates=("sum", "count"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        row1 = outputs[1]
        self.assertEqual(row1.frame, ((0, 1), (0, 2), (0, 3), (1, 4), (1, 5)))
        self.assertEqual(row1.aggregates, {"sum": 15, "count": 4})  # 2+4+10+(-1)
        # Row 7 lives in the last group of p1: forward offset clamps.
        row7 = outputs[7]
        self.assertEqual(row7.group_index, 2)
        self.assertEqual(row7.frame, ((2, 6), (2, 7)))
        self.assertEqual(row7.aggregates, {"sum": 5, "count": 1})

    def test_preceding_groups_look_back(self) -> None:
        spec = GroupFrameSpec(preceding_groups=1, aggregates=("sum", "count", "min"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        row6 = outputs[6]
        self.assertEqual(row6.frame, ((1, 4), (1, 5), (2, 6), (2, 7)))
        self.assertEqual(row6.aggregates, {"sum": 14, "count": 3, "min": -1})

    def test_current_row_exclusion(self) -> None:
        spec = GroupFrameSpec(exclusion=CURRENT_ROW, aggregates=("sum", "count"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        self.assertEqual(outputs[1].aggregates, {"sum": 4, "count": 1})
        self.assertEqual(outputs[2].aggregates, {"sum": 6, "count": 2})
        # NULL row: excluding it changes nothing because it was never counted.
        self.assertEqual(outputs[6].aggregates, {"sum": 5, "count": 1})

    def test_group_exclusion(self) -> None:
        spec = GroupFrameSpec(following_groups=1, exclusion=GROUP,
                              aggregates=("sum", "count"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        # Current peer group (2,4) is removed; next group adds 10 and -1.
        self.assertEqual(outputs[1].aggregates, {"sum": 9, "count": 2})

    def test_ties_exclusion_keeps_current_row(self) -> None:
        spec = GroupFrameSpec(exclusion=TIES, aggregates=("count", "min"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        # TIES keeps self only within its group; NULL peer was never counted.
        self.assertEqual(outputs[2].aggregates, {"count": 0, "min": None})
        self.assertEqual(outputs[1].aggregates, {"count": 1, "min": 2})
        self.assertEqual(outputs[3].aggregates, {"count": 1, "min": 4})

    def test_ties_exclusion_with_following_group(self) -> None:
        spec = GroupFrameSpec(following_groups=1, exclusion=TIES,
                              aggregates=("sum", "count"))
        outputs = {o.row_id: o for o in self.run_spec(spec)}
        # Self 2 plus the next group (10, -1).
        self.assertEqual(outputs[1].aggregates, {"sum": 11, "count": 3})

    def test_min_is_withdrawable_across_excluded_group(self) -> None:
        rows = [
            {"partition": "p", "order_key": 1, "row_id": 1, "value": -100},
            {"partition": "p", "order_key": 1, "row_id": 2, "value": 4},
            {"partition": "p", "order_key": 2, "row_id": 3, "value": 9},
        ]
        spec = GroupFrameSpec(following_groups=1, exclusion=GROUP,
                              aggregates=("min",))
        outputs = {o.row_id: o for o in
                   run_batches(spec, list(iter_sorted_chunks(rows, [1])))}
        # -100 belonged to the excluded group; min must fall back to 9.
        self.assertEqual(outputs[1].aggregates["min"], 9)
        self.assertEqual(outputs[2].aggregates["min"], 9)

    def test_no_aggregate_and_bad_config(self) -> None:
        with self.assertRaises(WindowError):
            GroupFrameSpec(aggregates=())
        with self.assertRaises(WindowError):
            GroupFrameSpec(aggregates=("avg",))
        with self.assertRaises(WindowError):
            GroupFrameSpec(aggregates=("sum", "sum"))
        with self.assertRaises(WindowError):
            GroupFrameSpec(following_groups=-1)
        with self.assertRaises(WindowError):
            GroupFrameSpec(exclusion="WHATEVER")


class ReferenceAgreementTests(unittest.TestCase):
    """The batched operator must equal the whole-partition reference."""

    def check(self, rows, sizes, spec) -> None:
        batches = list(iter_sorted_chunks(rows, sizes))
        actual = run_batches(spec, batches)
        expected = reference_window(spec, rows)
        self.assertEqual(len(actual), len(expected))
        for got, want in zip(actual, expected):
            self.assertEqual(got.row_id, want.row_id)
            self.assertEqual(got.group_index, want.group_index)
            self.assertEqual(got.frame, want.frame)
            self.assertEqual(got.aggregates, want.aggregates)

    def test_all_exclusions_and_offsets(self) -> None:
        rows = mixed_partition_rows()
        for exclusion in EXCLUSIONS:
            for preceding, following in ((0, 0), (1, 0), (0, 1), (1, 1),
                                         (2, 1), (0, 3), (3, 0), (2, 2)):
                spec = GroupFrameSpec(preceding_groups=preceding,
                                      following_groups=following,
                                      exclusion=exclusion)
                for sizes in ([1], [2], [1, 3, 2], [5, 1]):
                    with self.subTest(exclusion=exclusion, p=preceding,
                                      f=following, sizes=sizes):
                        self.check(rows, sizes, spec)

    def test_peer_across_three_batches(self) -> None:
        rows = peer_across_three_batches()
        spec = GroupFrameSpec(preceding_groups=1, following_groups=2)
        for sizes in ([1], [2, 1, 1], [3, 4], [1, 1, 1, 1, 1, 1, 1, 1, 1, 1]):
            with self.subTest(sizes=sizes):
                self.check(rows, sizes, spec)


if __name__ == "__main__":
    unittest.main()
