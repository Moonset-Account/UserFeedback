"""Grouping, filtering and level navigation."""

import unittest

from group_cursor import BookmarkError, GroupCursor, Predicate

from tests.fixtures import a_only, b_only, both_filters, build_store


class GroupingTests(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.snapshot = self.store.snapshot()

    def _pks(self, cursor):
        return [g.master_pk for g in iter(cursor.next_group, None)]

    def test_both_filters_select_masters_visible_on_both_sides(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        self.assertEqual(self._pks(cursor), [1, 6])

    def test_a_only_filter_selection(self):
        cursor = GroupCursor(self.store, self.snapshot, a_only())
        self.assertEqual(self._pks(cursor), [1, 3, 6])

    def test_b_only_filter_selection_includes_master_without_table_a(self):
        # Table A is optional here: master 4 has no A rows but still appears.
        cursor = GroupCursor(self.store, self.snapshot, b_only())
        self.assertEqual(self._pks(cursor), [1, 4, 6])

    def test_missing_optional_child_table_yields_empty_group(self):
        cursor = GroupCursor(self.store, self.snapshot, b_only())
        groups = {g.master_pk: g for g in iter(cursor.next_group, None)}
        group4 = groups[4]
        self.assertEqual(list(group4.subgroups()), [])
        self.assertEqual([row.pk for row in group4.items()], [203])

    def test_master_with_no_children_at_all_appears_with_empty_streams(self):
        cursor = GroupCursor(self.store, self.snapshot)  # no required filters
        groups = {g.master_pk: g for g in iter(cursor.next_group, None)}
        self.assertEqual(sorted(groups), [1, 2, 3, 4, 5, 6])
        self.assertEqual(list(groups[5].subgroups()), [])
        self.assertEqual(list(groups[5].items()), [])

    def test_same_key_different_physical_rows_are_kept(self):
        cursor = GroupCursor(self.store, self.snapshot)  # every master is a group
        first = cursor.next_group()
        second = cursor.next_group()
        self.assertEqual(first.key_value, "shared")
        self.assertEqual(second.key_value, "shared")
        self.assertNotEqual(first.master_pk, second.master_pk)

    def test_expanded_children_are_filtered_per_side(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        self.assertEqual([row.pk for row in group.subgroups()], [101, 102])
        self.assertEqual([row.pk for row in group.items()], [201])

    def test_children_remain_lazy_and_independent(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        self.store.stats.reset()
        a_stream = group.subgroups()
        b_stream = group.items()
        self.assertEqual(self.store.stats.a_rows, 0)
        self.assertEqual(self.store.stats.b_rows, 0)
        self.assertEqual(next(a_stream).pk, 101)
        self.assertEqual(self.store.stats.a_rows, 1)
        self.assertEqual(self.store.stats.b_rows, 0, "reading A must not touch B")
        self.assertEqual(next(b_stream).pk, 201)
        self.assertEqual(self.store.stats.b_rows, 1)
        self.assertEqual(self.store.stats.a_rows, 1, "reading B must not re-read A")

    def test_group_up_returns_master_cursor_past_that_group(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        self.assertIs(group.up(), cursor)
        self.assertEqual(cursor.next_group().master_pk, 6)

    def test_skip_group_skips_whole_group(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        self.assertTrue(cursor.skip_group())
        self.assertEqual(cursor.next_group().master_pk, 6)
        self.assertFalse(cursor.skip_group())
        self.assertIsNone(cursor.next_group())

    def test_skip_groups_counts_only_existing_groups(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        self.assertEqual(cursor.skip_groups(10), 2)
        self.assertEqual(cursor.position, 6)

    def test_skip_groups_rejects_negative(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        with self.assertRaises(ValueError):
            cursor.skip_groups(-1)

    def test_group_at_reopens_by_physical_row(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        cursor.skip_groups(2)
        group = cursor.group_at(1)
        self.assertEqual(group.master_pk, 1)
        self.assertEqual([row.pk for row in group.subgroups()], [101, 102])

    def test_group_at_missing_row_raises(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        with self.assertRaises(BookmarkError):
            cursor.group_at(999)

    def test_child_stream_can_skip_and_bookmark(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        stream = group.subgroups()
        self.assertEqual(stream.skip(1), 1)
        self.assertEqual(stream.last_child_pk, 101)
        self.assertEqual(stream.next().pk, 102)
        self.assertEqual(stream.skip(5), 0)
        book = stream.bookmark()
        self.assertEqual(book.level, "a")
        self.assertEqual(book.child_after_pk, 102)

    def test_child_stream_parent_goes_back_to_group(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        stream = group.subgroups()
        next(stream)
        self.assertIs(stream.parent(), group)

    def test_unknown_table_name_rejected(self):
        cursor = GroupCursor(self.store, self.snapshot, both_filters())
        group = cursor.next_group()
        with self.assertRaises(ValueError):
            group.visible("c")

    def test_filter_predicate_names_are_exposed(self):
        filters = both_filters()
        self.assertEqual(filters.key, ("a.score>=2", "b.rank>=2"))
        self.assertEqual(filters.predicate_for("a").name, "a.score>=2")
        self.assertIsInstance(filters.a, Predicate)


if __name__ == "__main__":
    unittest.main()
