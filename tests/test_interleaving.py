"""Interleaved navigation, empty inputs and boundary positions."""

import unittest

from group_cursor import (
    CursorError,
    Filters,
    GroupA,
    GroupB,
    GroupCursor,
    MasterRow,
    TableStore,
    restore,
)

from tests.fixtures import both_filters, build_store, rank_at_least


class InterleavingTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.stat = self.store.snapshot()

    def test_two_cursors_on_same_snapshot_advance_independently(self):
        left = GroupCursor(self.store, self.stat, both_filters())
        right = GroupCursor(self.store, self.stat, both_filters())
        self.assertEqual(left.next_group().master_pk, 1)
        self.assertEqual(right.next_group().master_pk, 1)
        self.assertEqual(left.next_group().master_pk, 6)
        self.assertEqual(right.next_group().master_pk, 6)
        self.assertIsNone(left.next_group())
        self.assertIsNone(right.next_group())

    def test_master_and_child_levels_interleaved(self):
        cursor = GroupCursor(self.store, self.stat, both_filters())
        first = cursor.next_group()
        a_stream = first.subgroups()
        b_stream = first.items()
        second = cursor.next_group()
        self.assertEqual(next(a_stream).pk, 101)
        self.assertEqual(next(b_stream).pk, 201)
        self.assertEqual(next(a_stream).pk, 102)
        # Second group's streams can be opened while the first group's are
        # still half-consumed; there is no shared child state.
        self.assertEqual([r.pk for r in second.items()], [204, 206])
        self.assertEqual(next(second.subgroups()).pk, 106)
        self.assertEqual(list(a_stream), [])
        self.assertEqual(list(b_stream), [])

    def test_walking_child_then_up_then_next_master(self):
        cursor = GroupCursor(self.store, self.stat, both_filters())
        group = cursor.next_group()
        stream = group.subgroups()
        self.assertEqual(next(stream).pk, 101)
        self.assertEqual(stream.parent().master_pk, 1)
        self.assertEqual(stream.parent().up().next_group().master_pk, 6)

    def test_bookmark_taken_mid_stream_then_continue_other_stream(self):
        cursor = GroupCursor(self.store, self.stat, both_filters())
        group = cursor.next_group()
        a_stream = group.subgroups()
        b_stream = group.items()
        next(a_stream)
        book = a_stream.bookmark()
        self.assertEqual(next(b_stream).pk, 201)
        resumed = restore(self.store, book)
        self.assertEqual([r.pk for r in resumed.child_stream()], [102])

    def test_interleaved_reads_stay_linear(self):
        store = TableStore()
        store.insert_master(MasterRow(1, "m", 1, 1))
        store.insert_master(MasterRow(2, "m", 1, 1))
        for i in range(20):
            store.insert_group_a(GroupA(1, 100 + i, "a", 5 if i % 2 else 0))
            store.insert_group_a(GroupA(2, 300 + i, "a", 5 if i % 2 else 0))
            store.insert_group_b(GroupB(1, 500 + i, "b", 5 if i % 2 else 0))
            store.insert_group_b(GroupB(2, 700 + i, "b", 5 if i % 2 else 0))
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        store.stats.reset()
        a_count = b_count = 0
        while True:
            group = cursor.next_group()
            if group is None:
                break
            a_it = group.subgroups()
            b_it = group.items()
            while True:
                a_row = next(a_it, None)
                b_row = next(b_it, None)
                if a_row is not None:
                    a_count += 1
                if b_row is not None:
                    b_count += 1
                if a_row is None and b_row is None:
                    break
        self.assertEqual(a_count, 20)  # 10 visible rows per master
        self.assertEqual(b_count, 20)
        # Per master and per side: 2 probe pulls plus 20 expansion pulls, so
        # 2 masters * 2 sides * 22 = 88, far below any Cartesian product (800).
        self.assertEqual(store.stats.child_rows, 2 * 2 * (20 + 2))
        self.assertLess(store.stats.child_rows, 20 * 20)


class EmptyAndBoundaryTests(unittest.TestCase):
    def test_empty_store(self):
        store = TableStore()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        self.assertIsNone(cursor.next_group())
        self.assertEqual(cursor.position, 0)
        self.assertFalse(cursor.skip_group())
        book = cursor.bookmark()
        resumed = restore(store, book).cursor
        self.assertIsNone(resumed.next_group())

    def test_master_table_with_only_empty_groups(self):
        store = TableStore()
        store.insert_master(MasterRow(1, "k", None, None))
        store.insert_master(MasterRow(2, "k", None, None))
        snap = store.snapshot()
        cursor = GroupCursor(store, snap)  # no required filters
        groups = [g.master_pk for g in iter(cursor.next_group, None)]
        self.assertEqual(groups, [1, 2])

    def test_bookmark_at_end_of_stream(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        cursor.skip_groups(10)
        book = cursor.bookmark()
        self.assertEqual(book.master_index, len(snap.masters))
        resumed = restore(store, book).cursor
        self.assertIsNone(resumed.next_group())

    def test_bookmark_at_start(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        book = cursor.bookmark()
        self.assertEqual(book.master_index, 0)
        self.assertEqual(restore(store, book).cursor.next_group().master_pk, 1)

    def test_deleted_master_does_not_shift_old_bookmark(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        self.assertEqual(cursor.next_group().master_pk, 1)
        book = cursor.bookmark()
        store.delete_master(6)
        resumed = restore(store, book).cursor
        # Old snapshot still has master 6 at its old position.
        self.assertEqual(resumed.next_group().master_pk, 6)

    def test_group_bookmark_is_immutable_after_mutation(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        group = cursor.next_group()
        book = group.bookmark()
        store.insert_group_a(GroupA(1, 150, "late", 9))
        self.assertEqual(len(book.snapshot.groups_a), len(snap.groups_a))
        resumed = restore(store, book).group
        self.assertEqual([r.pk for r in resumed.subgroups()], [101, 102])

    def test_filter_on_absent_optional_side(self):
        store = TableStore()
        store.insert_master(MasterRow(1, "no-a", None, 1))
        store.insert_master(MasterRow(2, "with-a", 1, 1))
        store.insert_group_a(GroupA(2, 10, "x", 1))
        store.insert_group_b(GroupB(1, 20, "y", 3))
        store.insert_group_b(GroupB(2, 21, "y", 4))
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, Filters(a=None, b=rank_at_least(2)))
        groups = [g.master_pk for g in iter(cursor.next_group, None)]
        self.assertEqual(groups, [1, 2])

    def test_closed_cursor_rejects_navigation(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, both_filters())
        group = cursor.next_group()
        cursor.close()
        with self.assertRaises(CursorError) as ctx:
            cursor.next_group()
        self.assertIn("closed", str(ctx.exception))
        with self.assertRaises(CursorError):
            group.bookmark()


if __name__ == "__main__":
    unittest.main()
