"""Boundary and interleaved transaction scenarios."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refconstraints import (  # noqa: E402
    ConstraintViolation,
    RefConstraints,
    UnsupportedChildren,
)


class ArityAndShapeBoundaryTests(unittest.TestCase):
    def test_read_does_not_fix_arity_but_write_does(self):
        s = RefConstraints()
        # A read on an unfixed store must not silently pin the arity.
        self.assertEqual(s.support_count((1, 2, 3)), 0)
        first = s.add_parent((1, 2))
        self.assertEqual(s.parent_rows()[0].id, first)
        # The write established arity 2; later writes and reads must match.
        with self.assertRaises(ConstraintViolation):
            s.add_parent((1, 2, 3))
        with self.assertRaises(ConstraintViolation):
            s.support_count((1, 2, 3))

    def test_explicit_columns_fix_arity(self):
        s = RefConstraints(key_columns=("a", "b"))
        self.assertEqual(s.support_count((1, 2)), 0)
        with self.assertRaises(ConstraintViolation):
            s.add_child((1, 2, 3))

    def test_empty_columns_one_column_key(self):
        s = RefConstraints()
        s.add_parent((1,))
        self.assertEqual(s.support_count((None,)), -1)
        self.assertEqual(s.support_count((1,)), 1)
        self.assertEqual(s.support_count((2,)), 0)

    def test_zero_column_key_is_immediately_satisfied(self):
        s = RefConstraints()
        s.add_child(())
        self.assertEqual(s.support_count(()), -1)
        self.assertEqual(s.unsupported_children(), ())


class InterleavedScenarioTests(unittest.TestCase):
    def setUp(self):
        self.s = RefConstraints(key_columns=("grp", "alt"))
        self.a = self.s.add_parent((1, "a"))
        self.b = self.s.add_parent((1, "b"))
        self.c = self.s.add_child((1, None))

    def test_remove_both_add_back_one_in_same_transaction(self):
        tx = self.s.transaction()
        tx.delete_parents([self.a, self.b])
        tx.add_parent((1, "c"))
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(self.s.support_count((1, None)), 1)

    def test_remove_both_add_partial_alternative_in_same_transaction(self):
        # A partial parent (1, None) also supports (1, None).
        tx = self.s.transaction()
        tx.delete_parents([self.a, self.b])
        tx.add_parent((1, None))
        self.assertTrue(tx.commit().committed)
        self.assertEqual(self.s.support_count((1, None)), 1)

    def test_add_then_remove_then_recommit_is_final_state_only(self):
        tx = self.s.transaction()
        tx.add_parent((1, "x"))
        tx.delete_parent(self.a)
        tx.delete_parent(self.b)
        # Still supported by (1, x).
        self.assertTrue(tx.commit().committed)

    def test_remove_all_but_leave_child_then_restore_next_transaction(self):
        tx = self.s.transaction()
        tx.delete_parents([self.a, self.b])
        result = tx.commit()
        self.assertFalse(result.committed)
        # Failed transaction did not remove anything; a following transaction
        # that adds a third alternative can now delete the originals.
        tx2 = self.s.transaction()
        d = tx2.add_parent((1, "c"))
        tx2.delete_parents([self.a, self.b])
        self.assertEqual(tx2.support_count((1, None)), 1)
        self.assertTrue(tx2.commit().committed)
        self.assertEqual(self.s.support_count((1, None)), 1)

    def test_child_repointed_and_old_group_deleted(self):
        tx = self.s.transaction()
        e = tx.add_parent((2, "z"))
        tx.update_child(self.c, (2, "z"))
        tx.delete_parents([self.a, self.b])
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(self.s.child_rows()[0].key, (2, "z"))
        self.assertEqual(len(self.s.parent_rows()), 1)

    def test_child_repoint_wins_over_stale_validation(self):
        # Delete parents first, then repoint the child to a surviving group.
        tx = self.s.transaction()
        tx.delete_parents([self.a, self.b])
        tx.add_parent((2, "z"))
        tx.update_child(self.c, (2, "z"))
        self.assertTrue(tx.commit().committed)

    def test_partial_child_narrowed_to_failure(self):
        tx = self.s.transaction()
        tx.update_child(self.c, (1, "a"))
        tx.delete_parent(self.a)
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, "a")])

    def test_partial_child_widened_to_success(self):
        s = RefConstraints(key_columns=("grp", "alt"))
        a = s.add_parent((1, "a"))
        c = s.add_child((1, "a"))
        tx = s.transaction()
        tx.update_child(c, (1, None))
        white = tx.update_child  # keep flake8 quiet about shadowing
        self.assertIsNotNone(white)
        tx.delete_parent(a)
        # (1, None) is partial and there is no parent left -> failure.
        self.assertFalse(tx.commit().committed)

    def test_partial_child_widened_then_covered(self):
        s = RefConstraints(key_columns=("grp", "alt"))
        a = s.add_parent((1, "a"))
        c = s.add_child((1, None))
        tx = s.transaction()
        tx.delete_parent(a)
        tx.add_parent((1, "b"))
        tx.update_child(c, (None, "b"))
        self.assertTrue(tx.commit().committed)
        self.assertEqual(s.support_count((None, "b")), 1)

    def test_bulk_delete_of_three_alternatives_kept_count_zero(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        ids = [s.add_parent((1, "a")), s.add_parent((1, "b")), s.add_parent((1, "c"))]
        c = s.add_child((1, None))
        tx = s.transaction()
        tx.delete_parents(ids)
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual(len(result.unsupported), 1)
        self.assertEqual(result.unsupported[0].child_id, c)


class PayloadAndIdentityTests(unittest.TestCase):
    def test_parent_ids_are_stable_after_failed_update(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        a = s.add_parent((1, "a"), {"n": 1})
        s.add_child((1, "a"))
        tx = s.transaction()
        tx.update_parent(a, new_key=(2, "a"))
        tx.commit()  # rejected
        self.assertEqual(s.parent_rows()[0].id, a)
        self.assertEqual(s.parent_rows()[0].key, (1, "a"))

    def test_new_parent_gets_next_id_in_transaction(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "a"))
        tx = s.transaction()
        new_id = tx.add_parent((1, "b"))
        self.assertGreater(new_id, 0)
        tx.commit()
        self.assertEqual([row.id for row in s.parent_rows()], [0, new_id])

    def test_child_id_preserved_across_update(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "a"))
        s.add_parent((2, "b"))
        c = s.add_child((1, "a"))
        tx = s.transaction()
        tx.update_child(c, (2, "b"))
        tx.commit()
        self.assertEqual(s.child_rows()[0].id, c)

    def test_payload_participates_in_unsupported_report(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        s.add_parent((1, "a"))
        s.add_child((1, "a"), {"label": "kept"})
        tx = s.transaction()
        tx.update_parent(0, new_key=(3, "c"))
        result = tx.commit()
        self.assertEqual(result.unsupported[0].payload, {"label": "kept"})


if __name__ == "__main__":
    unittest.main()
