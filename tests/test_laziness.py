"""Counted, delayed readers: laziness and Cartesian-product avoidance."""

import time
import unittest

from group_cursor import (
    CountedDelayedReader,
    Filters,
    GroupA,
    GroupB,
    GroupCursor,
    MasterRow,
    TableStore,
)

from tests.fixtures import build_store, rank_at_least, score_at_least


def big_store(a_rows: int = 50, b_rows: int = 40) -> TableStore:
    """Two masters, each with many A rows and many B rows.

    Master 1 is fully visible (first row on each side matches).  Master 2 has
    no visible A row at all, so it fails at the A stage and B must not be read.
    """

    store = TableStore()
    store.insert_master(MasterRow(1, "big-visible", 1, 1))
    store.insert_master(MasterRow(2, "big-invisible-a", 1, 1))
    for i in range(a_rows):
        store.insert_group_a(GroupA(1, 1000 + i, f"a{i}", 9 if i == 0 else 0))
        store.insert_group_a(GroupA(2, 2000 + i, f"b{i}", 0))
    for i in range(b_rows):
        store.insert_group_b(GroupB(1, 3000 + i, "c", 9 if i == 0 else 0))
        store.insert_group_b(GroupB(2, 4000 + i, "d", 9))
    return store


class CrossProductTests(unittest.TestCase):
    def test_qualifying_probe_stops_at_first_match_per_side(self):
        store = big_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))
        store.stats.reset()
        group = cursor.next_group()
        self.assertEqual(group.master_pk, 1)
        # One A row and one B row suffice to prove qualification.
        self.assertEqual(store.stats.a_rows, 1)
        self.assertEqual(store.stats.b_rows, 1)
        self.assertEqual(store.stats.child_rows, 2)

    def test_skipping_master_with_big_children_never_cross_joins(self):
        a_rows, b_rows = 50, 40
        store = big_store(a_rows, b_rows)
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))
        store.stats.reset()
        self.assertTrue(cursor.skip_group())  # master 1
        self.assertFalse(cursor.skip_group())  # master 2, fails on A
        # Bound: at most a_rows + b_rows pulls for the two masters combined.
        self.assertLessEqual(store.stats.child_rows, a_rows + b_rows)
        self.assertLess(store.stats.child_rows, a_rows * b_rows)
        # Master 2 fails at the A stage, so its B table is untouched.
        self.assertEqual(store.stats.per_master_b[2], 0)

    def test_skipping_does_not_expand_children_of_the_skipped_group(self):
        store = big_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))
        store.stats.reset()
        cursor.skip_group()
        # Qualification cost only; no full table expansion happened.
        self.assertLessEqual(store.stats.a_rows, 2)
        self.assertLessEqual(store.stats.b_rows, 2)

    def test_expanding_group_reads_only_requested_side(self):
        store = big_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))
        group = cursor.next_group()
        store.stats.reset()
        first = next(group.subgroups())
        self.assertEqual(first.pk, 1000)
        self.assertEqual(store.stats.b_rows, 0)

    def test_child_streams_are_independent_not_zipped(self):
        store = big_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))
        group = cursor.next_group()
        store.stats.reset()
        a_stream = group.subgroups()
        b_stream = group.items()
        a_list = []
        for _ in range(50):
            try:
                a_list.append(next(a_stream))
            except StopIteration:
                break
        # Draining A fully must not have read a single B row.
        self.assertEqual(store.stats.b_rows, 0)
        self.assertEqual(len(a_list), 1, "only the first A row is visible (score>=2)")
        self.assertEqual(store.stats.a_rows, 50)
        self.assertEqual(store.stats.child_rows, 50)  # not 50 * 40


class DelayTests(unittest.TestCase):
    def test_untouched_cursor_costs_nothing(self):
        store = TableStore(delay=0.02)
        for i in range(5):
            store.insert_master(MasterRow(i + 1, f"k{i}", None, None))
        snap = store.snapshot()
        started = time.monotonic()
        cursor = GroupCursor(store, snap)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.05)
        self.assertEqual(store.stats.trace, [])

    def test_per_row_delay_scales_with_rows_actually_read(self):
        delay = 0.005
        store = big_store(a_rows=40, b_rows=40)
        store.delay = delay
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=score_at_least(2), b=rank_at_least(2)))

        store.stats.reset()
        started = time.monotonic()
        cursor.skip_group()  # master 1: 2 rows read
        first_elapsed = time.monotonic() - started
        self.assertEqual(store.stats.child_rows, 2)
        # Two delayed rows: roughly 2*delay, far below a full cross product.
        self.assertLess(first_elapsed, delay * 50)

        store.stats.reset()
        started = time.monotonic()
        cursor.skip_group()  # master 2: reads all 40 A rows, no B rows
        second_elapsed = time.monotonic() - started
        self.assertEqual(store.stats.a_rows, 40)
        self.assertEqual(store.stats.b_rows, 0)
        # 40 delayed rows, not 40*40.
        self.assertLess(second_elapsed, delay * 400)

    def test_reader_counts_each_pulled_row(self):
        store = build_store()
        snap = store.snapshot()
        reader = store.group_a_reader(snap, 1)
        self.assertIsInstance(reader, CountedDelayedReader)
        self.assertEqual(reader.pull().pk, 101)
        self.assertEqual(reader.pull().pk, 102)
        self.assertIsNone(reader.pull())
        self.assertIsNone(reader.pull())
        self.assertEqual(store.stats.per_master_a[1], 2)
        self.assertEqual(reader.pulled, 2)

    def test_master_reader_counts_master_rows(self):
        store = build_store()
        snap = store.snapshot()
        reader = store.master_reader(snap)
        pks = [row.pk for row in reader]
        self.assertEqual(pks, [1, 2, 3, 4, 5, 6])
        self.assertEqual(store.stats.master_rows, 6)

    def test_master_reader_with_start_offset_is_counted(self):
        store = build_store()
        snap = store.snapshot()
        reader = store.master_reader(snap, start=4)
        self.assertEqual([row.pk for row in reader], [5, 6])
        self.assertEqual(store.stats.master_rows, 2)


if __name__ == "__main__":
    unittest.main()
