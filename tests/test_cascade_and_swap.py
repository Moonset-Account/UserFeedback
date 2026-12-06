"""Swap, multi-rename chain, and user/cascade overlap tests."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import FixtureTestCase


class TestKeySwap(FixtureTestCase):
    def test_two_parent_keys_swap_in_one_statement(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P2"}),
                sa.Update(self.parent, 2, {"id": "P1"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)

        parent = result.transition("parent")
        self.assertEqual(parent.change_for(1).after.value("id"), "P2")
        self.assertEqual(parent.change_for(2).after.value("id"), "P1")

        child = result.transition("child")
        self.assertEqual(sorted(child.row_ids), [10, 11])
        self.assertEqual(child.change_for(10).after.value("parent_id"), "P2")
        self.assertEqual(child.change_for(11).after.value("parent_id"), "P2")
        self.assertEqual(child.change_for(10).before.value("parent_id"), "P1")
        self.assertEqual(child.change_for(11).before.value("parent_id"), "P1")
        # Row 12 references P3, which is untouched by the swap, so it is absent.
        self.assertFalse(child.has_row(12))
        self.assertEqual(db.row(self.child, 12).value("parent_id"), "P3")

    def test_swap_does_not_double_apply(self):
        """A naive in-place loop would map P1->P2 twice or skip a child."""
        rows = {
            "parent": {1: {"id": "P1", "name": "one"}, 2: {"id": "P2", "name": "two"}},
            "child": {
                10: {"id": "C1", "parent_id": "P1", "note": "a"},
                11: {"id": "C2", "parent_id": "P2", "note": "b"},
                12: {"id": "C3", "parent_id": "P1", "note": "c"},
            },
        }
        db = self.make_db(rows)
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P2"}),
                sa.Update(self.parent, 2, {"id": "P1"}),
            ]
        )
        self.assertTrue(result.committed)
        self.assertEqual(db.row(self.child, 10).value("parent_id"), "P2")
        self.assertEqual(db.row(self.child, 11).value("parent_id"), "P1")
        self.assertEqual(db.row(self.child, 12).value("parent_id"), "P2")

    def test_repeated_rename_in_one_statement(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P9"}),
                sa.Update(self.parent, 1, {"id": "P1X"}),
            ]
        )
        self.assertTrue(result.committed)
        change = result.transition("parent").change_for(1)
        self.assertEqual(change.before.value("id"), "P1")
        self.assertEqual(change.after.value("id"), "P1X")
        self.assertEqual(change.causes, {"user"})
        child_change = result.transition("child").change_for(10)
        self.assertEqual(child_change.after.value("parent_id"), "P1X")
        self.assertEqual(child_change.after.value("note"), "alpha")


class TestUserAndCascadeOverlap(FixtureTestCase):
    def test_row_modified_by_user_and_cascade_appears_once(self):
        """Row 10 has its FK renamed by both an explicit user update and the cascade."""
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Update(self.child, 10, {"parent_id": "P1"}),  # no-op value on purpose
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        changes = result.transition("child").changes
        self.assertEqual(len(changes), 2)  # 10 and 11, not 3
        row10 = result.transition("child").change_for(10)
        self.assertEqual(row10.causes, {"user", "cascade"})
        self.assertEqual(row10.before.value("parent_id"), "P1")
        self.assertEqual(row10.after.value("parent_id"), "P1X")
        # Row 11 is cascade-only.
        self.assertEqual(result.transition("child").change_for(11).causes, {"cascade"})
        # Before/after maps still align by stable row id and contain the row once.
        self.assertEqual(set(result.transition("child").before), {10, 11})
        self.assertEqual(set(result.transition("child").after), {10, 11})

    def test_user_updates_other_column_and_is_cascaded(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Update(self.child, 10, {"note": "noted"}),
            ]
        )
        self.assertTrue(result.committed)
        row10 = result.transition("child").change_for(10)
        self.assertEqual(row10.causes, {"user", "cascade"})
        self.assertEqual(row10.after.value("note"), "noted")
        self.assertEqual(row10.after.value("parent_id"), "P1X")
        self.assertEqual(len(result.transition("child").changes), 2)

    def test_user_moves_child_to_different_parent_then_both_renamed(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.child, 10, {"parent_id": "P3"}),
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Update(self.parent, 3, {"id": "P3X"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        row10 = result.transition("child").change_for(10)
        self.assertEqual(row10.causes, {"user", "cascade"})
        self.assertEqual(row10.before.value("parent_id"), "P1")
        self.assertEqual(row10.after.value("parent_id"), "P3X")
        # Row 11 still follows parent 1.
        self.assertEqual(result.transition("child").change_for(11).after.value("parent_id"), "P1X")

    def test_delete_child_and_rename_parent(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Delete(self.child, 11),
            ]
        )
        self.assertTrue(result.committed)
        child = result.transition("child")
        self.assertEqual(sorted(child.row_ids), [10, 11])
        self.assertEqual(child.change_for(11).causes, {"user"})
        self.assertIsNone(child.change_for(11).after)
        self.assertEqual(child.change_for(10).causes, {"cascade"})


if __name__ == "__main__":
    unittest.main()
