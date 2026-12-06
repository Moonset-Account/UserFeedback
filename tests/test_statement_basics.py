"""Tests for the normal-path statement execution and transition tables."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import FixtureTestCase


class TestSingleOperation(FixtureTestCase):
    def test_update_parent_key_cascades_to_child(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 1, {"id": "P1X"}))

        self.assertTrue(result.committed)
        self.assertEqual((result.before_version, result.after_version), (0, 1))
        parent = result.transition("parent")
        self.assertEqual([c.row_id for c in parent.changes], [1])
        self.assertEqual(parent.change_for(1).before.value("id"), "P1")
        self.assertEqual(parent.change_for(1).after.value("id"), "P1X")
        self.assertEqual(parent.change_for(1).causes, {"user"})

        child = result.transition("child")
        self.assertEqual(sorted(c.row_id for c in child.changes), [10, 11])
        for change in child.changes:
            self.assertEqual(change.causes, {"cascade"})
            self.assertEqual(change.before.value("parent_id"), "P1")
            self.assertEqual(change.after.value("parent_id"), "P1X")
            # The child's own business columns other than the FK are untouched.
            self.assertEqual(change.after.value("note"), change.before.value("note"))

        # The child whose parent was not renamed is not in the transition table.
        self.assertFalse(child.has_row(12))
        self.assertTrue(db.rows(self.child)[12].value("parent_id") == "P3")

    def test_update_non_key_column_has_no_cascade(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 1, {"name": "renamed"}))
        self.assertTrue(result.committed)
        self.assertEqual(len(result.transition("parent").changes), 1)
        self.assertEqual(len(result.transition("child").changes), 0)
        self.assertEqual(dict(result.transition("child").before), {})

    def test_update_child_own_column(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.child, 12, {"note": "gamma-2"}))
        self.assertTrue(result.committed)
        change = result.transition("child").change_for(12)
        self.assertEqual(change.after.value("note"), "gamma-2")
        self.assertEqual(change.after.value("parent_id"), "P3")
        self.assertEqual(change.causes, {"user"})
        self.assertEqual(len(result.transition("parent").changes), 0)

    def test_delete_child_only(self):
        db = self.make_db()
        result = db.execute(sa.Delete(self.child, 11))
        self.assertTrue(result.committed)
        child = result.transition("child")
        self.assertEqual(len(child.changes), 1)
        change = child.change_for(11)
        self.assertTrue(change.deleted)
        self.assertIsNone(change.after)
        self.assertEqual(change.before.to_dict(), {"id": "C2", "parent_id": "P1", "note": "beta"})
        self.assertNotIn(11, child.after)
        self.assertNotIn(11, db.rows(self.child))
        self.assertEqual(result.transition("parent").changes, ())

    def test_delete_parent_without_children(self):
        rows = {
            "parent": {5: {"id": "P5", "name": "five"}},
            "child": {},
        }
        db = self.make_db(rows)
        result = db.execute(sa.Delete(self.parent, 5))
        self.assertTrue(result.committed)
        change = result.transition("parent").change_for(5)
        self.assertIsNone(change.after)
        self.assertEqual(change.causes, {"user"})


class TestStatementAtomicity(FixtureTestCase):
    def test_multiple_operations_are_one_statement(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"name": "uno"}),
                sa.Update(self.child, 12, {"note": "g2"}),
                sa.Delete(self.child, 11),
            ]
        )
        self.assertTrue(result.committed)
        self.assertEqual(result.statement_id, "stmt-1")
        self.assertEqual(len(result.transition("parent").changes), 1)
        self.assertEqual(len(result.transition("child").changes), 2)
        self.assertEqual(sorted(c.row_id for c in result.transition("child").changes), [11, 12])

    def test_statement_ids_and_versions_advance(self):
        db = self.make_db()
        a = db.execute(sa.Update(self.child, 10, {"note": "a"}))
        b = db.execute(sa.Update(self.child, 10, {"note": "b"}))
        c = db.execute(sa.Update(self.child, 10, {"note": "c"}), statement_id="manual")
        self.assertEqual([a.statement_id, b.statement_id, c.statement_id], ["stmt-1", "stmt-2", "manual"])
        self.assertEqual([a.after_version, b.after_version, c.after_version], [1, 2, 3])
        for prev, cur in ((a, b), (b, c)):
            self.assertEqual(cur.before_version, prev.after_version)

    def test_snapshot_is_read_only_and_stable(self):
        db = self.make_db()
        db.execute(sa.Update(self.parent, 1, {"id": "P1X"}))
        snap = db.snapshot()
        self.assertEqual(snap.version, 1)
        self.assertEqual(snap.rows("parent")[1].value("id"), "P1X")
        with self.assertRaises(TypeError):
            snap.rows("parent")[1].values["id"] = "mutated"

    def test_history_is_isolated_deep_copies(self):
        db = self.make_db()
        rows = {"parent": {1: {"id": "P1", "name": ["one"]}}, "child": {}}
        db = self.make_db(rows)
        result = db.execute(sa.Update(self.parent, 1, {"name": ["ONE"]}))
        self.assertEqual(result.transition("parent").change_for(1).before.value("name"), ["one"])
        result.transition("parent").change_for(1).after.value("name").append("x")
        self.assertEqual(db.row(self.parent, 1).value("name"), ["ONE"])

    def test_baseline_row_images_cover_all_rows(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 2, {"id": "P2X"}),
                sa.Delete(self.child, 11),
            ]
        )
        parent = result.transition("parent")
        child = result.transition("child")
        self.assertEqual(parent.before[2].to_dict(), {"id": "P2", "name": "two"})
        self.assertEqual(parent.after[2].to_dict(), {"id": "P2X", "name": "two"})
        self.assertEqual(list(child.before), [11])
        self.assertEqual(child.after, {})


if __name__ == "__main__":
    unittest.main()
