"""Bookmarks: snapshot/filter binding, resume positions, and level round trips."""

import unittest

from group_cursor import (
    Bookmark,
    BookmarkError,
    FilterMismatch,
    Filters,
    GroupA,
    GroupCursor,
    MasterRow,
    SnapshotError,
    TableStore,
    restore,
)

from tests.fixtures import (
    a_only,
    b_only,
    both_filters,
    build_store,
    rank_at_least,
    score_at_least,
)

class RootBookmarkTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.snapshot = self.store.snapshot()

    def test_root_bookmark_resumes_at_next_candidate(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        self.assertEqual(cursor.next_group().master_pk, 1)
        book = cursor.bookmark()
        resumed = restore(self.store, book).cursor
        self.assertEqual(resumed.position, 1)
        self.assertEqual(resumed.next_group().master_pk, 6)

    def test_bookmark_bound_to_snapshot_version(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        book = cursor.bookmark()
        self.assertEqual(book.snapshot_version, self.snapshot.version)
        self.assertIs(book.snapshot, self.snapshot)

    def test_resume_rejects_filter_mismatch(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        book = cursor.bookmark()
        with self.assertRaises(FilterMismatch):
            restore(self.store, book, Filters(a=score_at_least(3), b=rank_at_least(2)))
        # The same signature is accepted (predicate identity is by name).
        restore(self.store, book, both_filters())

    def test_resume_rejects_foreign_snapshot(self):
        other = TableStore()
        other.insert_master(MasterRow(1, "x", None, None))
        foreign = other.snapshot()
        with self.assertRaises(SnapshotError):
            GroupCursor(self.store, foreign, both_filters())

    def test_later_inserts_do_not_change_resume_position(self):
        first_snapshot = self.store.snapshot()  # version N
        cursor = GroupCursor(self.store, first_snapshot, both_filters())
        self.assertEqual(cursor.next_group().master_pk, 1)
        book = cursor.bookmark()
        # Mutate heavily after the bookmark was taken.
        self.store.delete_master(1)
        self.store.insert_master(MasterRow(0, "brand-new", None, None))
        self.store.insert_group_a(GroupA(7, 999, "new", 9))
        later_snapshot = self.store.snapshot()
        resumed = restore(self.store, book).cursor
        self.assertEqual(resumed.snapshot.version, first_snapshot.version)
        # Still the old snapshot: master 1 exists, new master 0 does not.
        self.assertEqual(resumed.next_group().master_pk, 6)
        self.assertIsNone(resumed.next_group())
        self.assertNotEqual(later_snapshot.version, first_snapshot.version)

    def test_deleted_child_does_not_remove_a_visible_row_for_old_bookmark(self):
        snap = self.store.snapshot()
        cursor = GroupCursor(self.store, snap, both_filters())
        group = cursor.next_group()  # master 1
        book = group.bookmark(table="a")
        self.store.delete_group_a(101)
        resumed = restore(self.store, book).group
        self.assertEqual([row.pk for row in resumed.subgroups()], [101, 102])

    def test_out_of_range_master_index_rejected(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        cursor.skip_groups(10)
        book = cursor.bookmark()
        # Snapshot has 6 masters, so index 6 is the only valid end position.
        self.assertEqual(book.master_index, 6)
        forged = Bookmark(
            snapshot=self.snapshot,
            filters=book.filters,
            level="root",
            master_index=7,
        )
        with self.assertRaises(BookmarkError):
            restore(self.store, forged)


class GroupBookmarkTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.snapshot = self.store.snapshot()
        self.cursor = GroupCursor(self.store, self.snapshot, both_filters())

    def test_group_bookmark_restores_expanded_group(self):
        group = self.cursor.next_group()
        book = group.bookmark()
        self.assertEqual(book.level, "group")
        resumed = restore(self.store, book)
        self.assertIsNotNone(resumed.group)
        self.assertEqual(resumed.group.master_pk, 1)
        self.assertEqual([r.pk for r in resumed.group.subgroups()], [101, 102])
        # Master continuation also works from the same bookmark.
        self.assertEqual(resumed.cursor.next_group().master_pk, 6)

    def test_group_bookmark_rejects_child_pk(self):
        group = self.cursor.next_group()
        with self.assertRaises(BookmarkError):
            group.bookmark(child_pk=101)

    def test_tampered_index_disagreeing_with_row_rejected(self):
        group = self.cursor.next_group()
        book = group.bookmark()
        forged = Bookmark(
            snapshot=book.snapshot,
            filters=book.filters,
            level="group",
            master_index=5,
            master_pk=1,
        )
        with self.assertRaises(BookmarkError):
            restore(self.store, forged)

    def test_missing_master_row_rejected(self):
        group = self.cursor.next_group()
        book = group.bookmark()
        forged = Bookmark(
            snapshot=book.snapshot,
            filters=book.filters,
            level="group",
            master_index=0,
            master_pk=999,
        )
        with self.assertRaises(BookmarkError):
            restore(self.store, forged)


class ChildBookmarkTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.snapshot = self.store.snapshot()
        self.cursor = GroupCursor(self.store, self.snapshot, both_filters())

    def test_child_bookmark_resumes_after_last_consumed_row(self):
        group = self.cursor.next_group()
        stream = group.items()
        self.assertEqual(next(stream).pk, 201)
        book = stream.bookmark()
        self.assertEqual(book.level, "b")
        self.assertEqual(book.child_after_pk, 201)
        resumed = restore(self.store, book)
        self.assertEqual([r.pk for r in resumed.child_stream()], [])

    def test_child_bookmark_with_multiple_remaining_rows(self):
        group = self.cursor.next_group()
        stream = group.subgroups()
        first = next(stream)
        book = stream.bookmark()
        self.assertEqual(first.pk, 101)
        resumed = restore(self.store, book)
        self.assertEqual([r.pk for r in resumed.child_stream()], [102])

    def test_child_bookmark_can_go_back_to_parent_group(self):
        group = self.cursor.next_group()
        stream = group.subgroups()
        next(stream)
        book = stream.bookmark()
        resumed = restore(self.store, book)
        self.assertIsNotNone(resumed.group)
        # Back at the group level, children restart from the beginning.
        self.assertEqual([r.pk for r in resumed.group.subgroups()], [101, 102])
        # And the parent group can return to the master stream.
        self.assertEqual(resumed.group.up().next_group().master_pk, 6)

    def test_child_bookmark_does_not_re_read_earlier_rows(self):
        group = self.cursor.next_group()
        stream = group.subgroups()
        next(stream)
        book = stream.bookmark()
        self.store.stats.reset()
        resumed = restore(self.store, book)
        remaining = list(resumed.child_stream())
        self.assertEqual([r.pk for r in remaining], [102])
        self.assertEqual(
            self.store.stats.per_master_a[1],
            1,
            "resume must start after the bookmarked row, not re-read 101",
        )
        self.assertNotIn(("b", 1), self.store.stats.trace)

    def test_bookmark_at_child_level_without_child_row_starts_at_beginning(self):
        group = self.cursor.next_group()
        book = group.bookmark(table="a")
        self.assertIsNone(book.child_after_pk)
        resumed = restore(self.store, book)
        self.assertEqual([r.pk for r in resumed.child_stream()], [101, 102])

    def test_child_bookmark_from_wrong_master_row_rejected(self):
        group = self.cursor.next_group()
        book = group.bookmark(table="a", child_pk=101)
        forged = Bookmark(
            snapshot=book.snapshot,
            filters=book.filters,
            level="a",
            master_index=2,
            master_pk=6,
            child_after_pk=101,
        )
        with self.assertRaises(BookmarkError):
            restore(self.store, forged)

    def test_root_level_bookmark_may_not_name_child_row(self):
        book = Bookmark(
            snapshot=self.snapshot,
            filters=both_filters(),
            level="root",
            master_index=0,
            child_after_pk=101,
        )
        with self.assertRaises(BookmarkError):
            restore(self.store, book)

    def test_non_bookmark_rejected(self):
        with self.assertRaises(BookmarkError):
            restore(self.store, object())


class FilterBindingTests(unittest.TestCase):
    def test_a_only_and_b_only_are_distinct_bindings(self):
        store = build_store()
        snap = store.snapshot()
        cursor = GroupCursor(store, snap, a_only())
        book = cursor.bookmark()
        with self.assertRaises(FilterMismatch):
            restore(store, book, b_only())
        self.assertEqual(restore(store, book).cursor.filters.key, a_only().key)
