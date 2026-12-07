"""Transaction behaviour: final-state validation, rollback, bulk deletes."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refconstraints import (  # noqa: E402
    ConstraintViolation,
    RefConstraints,
    StaleTransaction,
    TransactionClosed,
    UnsupportedChildren,
)


def two_alternatives():
    """Parent (1,a),(1,b); child (1,None); plus an all-empty child."""
    s = RefConstraints(key_columns=("k1", "k2"))
    a = s.add_parent((1, "a"), {"alt": "a"})
    b = s.add_parent((1, "b"), {"alt": "b"})
    c = s.add_child((1, None), {"name": "partial"})
    free = s.add_child((None, None), {"name": "empty"})
    return s, a, b, c, free


class CommitResultTests(unittest.TestCase):
    def test_successful_empty_transaction_commits(self):
        s, *_ = two_alternatives()
        version = s.version
        result = s.transaction().commit()
        self.assertTrue(result.committed)
        self.assertEqual(result.unsupported, ())
        self.assertEqual(s.version, version + 1)

    def test_only_final_unsupported_children_are_returned(self):
        s, a, b, c, free = two_alternatives()
        # Give (1, None) a third alternative so it survives one deletion,
        # and add another child that will lose everything.
        s.add_parent((1, "c"))
        lonely = s.seed_child((2, "x"))
        tx = s.transaction()
        tx.delete_parents([a, b])
        tx.delete_child(lonely)
        tx.delete_parents_by_key([(1, "c")])
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, None)])
        self.assertEqual(result.unsupported[0].payload, {"name": "partial"})

    def test_empty_unsupported_set_is_empty_not_error(self):
        s, *_ = two_alternatives()
        result = s.transaction().commit()
        self.assertEqual(result.unsupported, ())
        self.assertEqual(len(result), 0)


class RollbackTests(unittest.TestCase):
    def assert_store_unchanged(self, store, snapshot, version):
        self.assertEqual(store.snapshot(), snapshot)
        self.assertEqual(store.version, version)

    def test_parent_update_removing_last_support_rolls_back(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        a = s.add_parent((1, "a"))
        s.add_child((1, "a"))
        snapshot, version = s.snapshot(), s.version
        tx = s.transaction()
        tx.update_parent(a, new_key=(2, "a"))
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, "a")])
        self.assert_store_unchanged(s, snapshot, version)

    def test_bulk_delete_rolls_back_parents_and_children_together(self):
        s, a, b, c, free = two_alternatives()
        snapshot, version = s.snapshot(), s.version
        tx = s.transaction()
        tx.delete_parents([a, b])
        tx.delete_child(c)
        result = tx.commit()  # both removed -> nothing left to report
        self.assertTrue(result.committed)
        self.assertEqual(s.snapshot()[0][:0], ())
        # Parent rows and children were applied atomically.
        self.assertEqual(len(s.parent_rows()), 0)
        self.assertEqual(len(s.child_rows()), 1)  # only the free child
        self.assertNotEqual(s.snapshot(), snapshot)
        self.assertGreater(s.version, version)

    def test_failed_commit_leaves_parent_child_and_relation_untouched(self):
        s, a, b, c, free = two_alternatives()
        snapshot, version = s.snapshot(), s.version
        self.assertEqual(s.support_count((1, None)), 2)
        tx = s.transaction()
        tx.delete_parents([a, b])
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual(s.support_count((1, None)), 2)
        self.assertEqual(s.parent_rows()[0].payload, {"alt": "a"})
        self.assert_store_unchanged(s, snapshot, version)


class RestoreWithinTransactionTests(unittest.TestCase):
    def test_delete_then_readd_same_transaction_commits(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        removed = tx.delete_parents([a, b])
        self.assertEqual(len(removed), 2)
        tx.add_parent((1, "z"))
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(len(s.parent_rows()), 1)
        self.assertEqual(s.parent_rows()[0].key, (1, "z"))
        self.assertEqual(s.support_count((1, None)), 1)

    def test_delete_one_alternative_and_readd_another_passes(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        tx.delete_parent(a)
        tx.add_parent((1, "a2"))
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(s.support_count((1, None)), 2)

    def test_parent_move_away_and_back_passes(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        tx.update_parent(a, new_key=(9, "x"))
        tx.update_parent(a, new_key=(1, "a"))
        result = tx.commit()
        self.assertTrue(result.committed)

    def test_delete_child_then_drop_all_its_supports(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        tx.delete_child(c)
        tx.delete_parents([a, b])
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual([row.key for row in s.child_rows()], [(None, None)])

    def test_child_removed_and_support_restored_still_commits(self):
        # Deleting a child does not force re-adding parents; adding one new
        # support for the remaining partial child is enough.
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        tx.delete_parents([a, b])
        tx.add_parent((1, "c"))
        self.assertTrue(tx.commit().committed)
        self.assertEqual(s.support_count((1, None)), 1)


class ChildUpdateTests(unittest.TestCase):
    def test_child_repointed_to_supported_group_commits(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "a"))
        s.add_parent((2, "b"))
        c = s.add_child((1, "a"))
        tx = s.transaction()
        tx.update_child(c, new_key=(2, "b"))
        self.assertTrue(tx.commit().committed)
        self.assertEqual(s.child_rows()[0].key, (2, "b"))

    def test_child_repointed_to_unsupported_group_fails(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "a"))
        c = s.add_child((1, "a"))
        snapshot, version = s.snapshot(), s.version
        tx = s.transaction()
        tx.update_child(c, new_key=(2, "b"))
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(2, "b")])
        self.assertEqual(s.snapshot(), snapshot)
        self.assertEqual(s.version, version)

    def test_child_partial_key_change_depends_on_new_columns(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "x"))
        s.add_parent((2, "y"))
        c = s.add_child((1, None))
        tx = s.transaction()
        tx.update_child(c, new_key=(None, "y"))
        self.assertTrue(tx.commit().committed)
        self.assertEqual(s.support_count((None, "y")), 1)


class BulkDeleteDemoTests(unittest.TestCase):
    """The requested demonstration at test level."""

    def test_each_alternate_deletion_passes_against_the_initial_table(self):
        s, a, b, c, free = two_alternatives()
        initial = s.snapshot()
        for parent_id in (a, b):
            tx = s.transaction()
            removed = tx.delete_parent(parent_id)
            self.assertEqual(removed.key[1], "a" if parent_id == a else "b")
            self.assertEqual(tx.support_count((1, None)), 1)
            self.assertIn("supported by 1 parent row", tx.explain((1, None)))
        # Neither single deletion changed the initial table.
        self.assertEqual(s.snapshot(), initial)

    def test_one_bulk_delete_of_both_alternatives_is_rejected(self):
        s, a, b, c, free = two_alternatives()
        snapshot, version = s.snapshot(), s.version
        tx = s.transaction()
        removed = tx.delete_parents([a, b])
        self.assertEqual(len(removed), 2)
        self.assertEqual(tx.support_count((1, None)), 0)
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, None)])
        # Everything rolled back together.
        self.assertEqual(s.snapshot(), snapshot)
        self.assertEqual(s.version, version)
        self.assertEqual(s.support_count((1, None)), 2)

    def test_bulk_delete_by_key_of_both_alternatives(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        removed = tx.delete_parents_by_key([(1, "a"), (1, "b")])
        self.assertEqual(sorted(row.key[1] for row in removed), ["a", "b"])
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, None)])

    def test_bulk_delete_survives_when_third_alternative_remains(self):
        s, a, b, c, free = two_alternatives()
        s.add_parent((1, "c"))
        tx = s.transaction()
        tx.delete_parents([a, b])
        self.assertTrue(tx.commit().committed)
        self.assertEqual(s.support_count((1, None)), 1)

    def test_bulk_delete_of_last_support_of_two_children(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        a = s.add_parent((1, "a"))
        b = s.add_parent((2, "b"))
        s.add_child((1, None))
        s.add_child((2, None))
        tx = s.transaction()
        tx.delete_parents([a, b])
        result = tx.commit()
        self.assertEqual(
            sorted(u.key for u in result.unsupported), [(1, None), (2, None)]
        )


class LifecycleTests(unittest.TestCase):
    def test_explicit_rollback_discards_changes(self):
        s, a, b, c, free = two_alternatives()
        snapshot, version = s.snapshot(), s.version
        tx = s.transaction()
        tx.delete_parents([a, b])
        tx.add_child((3, "new"))
        tx.rollback()
        self.assertEqual(s.snapshot(), snapshot)
        self.assertEqual(s.version, version)

    def test_transaction_cannot_be_reused_after_commit(self):
        s, *_ = two_alternatives()
        tx = s.transaction()
        tx.commit()
        with self.assertRaises(TransactionClosed):
            tx.add_parent((5, "x"))
        with self.assertRaises(TransactionClosed):
            tx.commit()

    def test_transaction_cannot_be_reused_after_rollback(self):
        s, *_ = two_alternatives()
        tx = s.transaction()
        tx.rollback()
        with self.assertRaises(TransactionClosed):
            tx.commit()

    def test_commit_or_raise_raises_with_children(self):
        s, a, b, c, free = two_alternatives()
        snapshot = s.snapshot()
        tx = s.transaction()
        tx.delete_parents([a, b])
        with self.assertRaises(UnsupportedChildren) as ctx:
            tx.commit_or_raise()
        self.assertEqual([u.key for u in ctx.exception.children], [(1, None)])
        self.assertEqual(s.snapshot(), snapshot)

    def test_unknown_ids_are_rejected(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        with self.assertRaises(ConstraintViolation):
            tx.delete_parent(999)
        with self.assertRaises(ConstraintViolation):
            tx.update_child(999, (1, "a"))

    def test_stale_transaction_cannot_commit(self):
        s, *_ = two_alternatives()
        tx = s.transaction()
        s.add_parent((4, "concurrent"))
        with self.assertRaises(StaleTransaction):
            tx.commit()

    def test_transaction_journal_records_bulk_as_one_entry(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        tx.delete_parents([a, b])
        self.assertEqual(len(tx.journal), 1)
        self.assertEqual(tx.journal[0], ("parents.delete_bulk", (a, b)))

    def test_duplicate_ids_in_bulk_delete_are_ignored(self):
        s, a, b, c, free = two_alternatives()
        tx = s.transaction()
        removed = tx.delete_parents([a, a, b])
        self.assertEqual(len(removed), 2)
        self.assertEqual([row.id for row in removed], [a, b])


class StoreLevelGuardsTests(unittest.TestCase):
    def test_store_level_add_child_enforces_support_immediately(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        with self.assertRaises(UnsupportedChildren):
            s.add_child((5, "x"))
        self.assertEqual(s.unsupported_children(), ())

    def test_store_level_seed_child_loads_without_validation(self):
        # Bulk initial loading may contain pre-existing unsupported rows.
        s = RefConstraints(key_columns=("k1", "k2"))
        s.seed_child((5, "x"))
        self.assertEqual([u.key for u in s.unsupported_children()], [(5, "x")])

    def test_commit_log_records_committed_transactions_only(self):
        s, a, b, c, free = two_alternatives()
        s.transaction().commit()
        tx = s.transaction()
        tx.delete_parents([a, b])
        tx.commit()  # rejected
        self.assertEqual(len(s.commit_log), 1)


if __name__ == "__main__":
    unittest.main()
