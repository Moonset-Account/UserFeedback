"""Constraint checking happens once, at statement end, and rolls back atomically."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import FixtureTestCase


class TestUniqueConstraint(FixtureTestCase):
    def test_duplicate_parent_key_rejected(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 1, {"id": "P2"}))
        self.assertFalse(result.committed)
        self.assertEqual(len(result.violations), 1)
        violation = result.violations[0]
        self.assertEqual(violation.kind, "UNIQUE")
        self.assertEqual(violation.table, "parent")
        self.assertEqual(violation.columns, ("id",))
        self.assertEqual(sorted(violation.row_ids), [1, 2])
        self.assertEqual(violation.key, ("P2",))

    def test_unique_transient_duplicate_inside_statement_is_fine(self):
        """P1 -> P2 while P2 also becomes P1 only has a unique final state."""
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P2"}),
                sa.Update(self.parent, 2, {"id": "P1"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)

    def test_duplicate_child_key_rejected(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.child, 10, {"id": "C2"}))
        self.assertFalse(result.committed)
        violation = result.violations[0]
        self.assertEqual((violation.kind, violation.table), ("UNIQUE", "child"))
        self.assertEqual(sorted(violation.row_ids), [10, 11])

    def test_secondary_unique_column_checked(self):
        parent, child = __import__("support").make_schema(child_unique=(("note",),))
        db = sa.Database(
            parent,
            child,
            rows={
                "parent": {1: {"id": "P1", "name": "one"}},
                "child": {
                    10: {"id": "C1", "parent_id": "P1", "note": "same"},
                    11: {"id": "C2", "parent_id": "P1", "note": "other"},
                },
            },
        )
        result = db.execute(sa.Update(child, 11, {"note": "same"}))
        self.assertFalse(result.committed)
        self.assertEqual(result.violations[0].columns, ("note",))
        self.assertEqual(sorted(result.violations[0].row_ids), [10, 11])

    def test_secondary_unique_swap_commits(self):
        parent, child = __import__("support").make_schema(child_unique=(("note",),))
        db = sa.Database(
            parent,
            child,
            rows={
                "parent": {1: {"id": "P1", "name": "one"}},
                "child": {
                    10: {"id": "C1", "parent_id": "P1", "note": "A"},
                    11: {"id": "C2", "parent_id": "P1", "note": "B"},
                },
            },
        )
        result = db.execute(
            [
                sa.Update(child, 10, {"note": "B"}),
                sa.Update(child, 11, {"note": "A"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)


class TestForeignKeyConstraint(FixtureTestCase):
    def test_child_pointing_at_missing_parent_rejected(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.child, 10, {"parent_id": "P404"}))
        self.assertFalse(result.committed)
        violation = result.violations[0]
        self.assertEqual((violation.kind, violation.table), ("FOREIGN_KEY", "child"))
        self.assertEqual(violation.row_ids, (10,))
        self.assertEqual(violation.key, ("P404",))

    def test_rename_without_cascade_would_orphan_child(self):
        """The cascade is what keeps the FK valid; the check runs at statement end."""
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 1, {"id": "P1X"}))
        self.assertTrue(result.committed)
        self.assertTrue(all(v.kind != "FOREIGN_KEY" for v in result.violations))

    def test_delete_referenced_parent_rejected(self):
        db = self.make_db()
        result = db.execute(sa.Delete(self.parent, 1))
        self.assertFalse(result.committed)
        kinds = [violation.kind for violation in result.violations]
        self.assertIn("FOREIGN_KEY", kinds)
        fk = [v for v in result.violations if v.kind == "FOREIGN_KEY"][0]
        self.assertEqual(sorted(fk.row_ids), [10, 11])

    def test_delete_parent_after_moving_children_commits(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.child, 10, {"parent_id": "P2"}),
                sa.Update(self.child, 11, {"parent_id": "P2"}),
                sa.Delete(self.parent, 1),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        self.assertIsNone(db.row(self.parent, 1))
        self.assertEqual(db.row(self.child, 10).value("parent_id"), "P2")

    def test_swap_and_orphan_in_same_statement_rejected_by_fk(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P2"}),
                sa.Update(self.parent, 2, {"id": "P1"}),
                sa.Update(self.child, 12, {"parent_id": "P9"}),
            ]
        )
        self.assertFalse(result.committed)
        self.assertEqual(result.violations[0].kind, "FOREIGN_KEY")
        self.assertEqual(result.violations[0].row_ids, (12,))


class TestStatementFailureRollsBack(FixtureTestCase):
    def test_failed_statement_leaves_state_and_version_untouched(self):
        db = self.make_db()
        before = db.snapshot()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P2"}),   # duplicate
                sa.Update(self.child, 10, {"note": "never applied"}),
            ]
        )
        self.assertFalse(result.committed)
        self.assertEqual(result.transitions, {})
        self.assertEqual(result.before_version, 0)
        self.assertEqual(result.after_version, 0)
        self.assertEqual(db.version, 0)
        after = db.snapshot()
        for table in ("parent", "child"):
            self.assertEqual(
                {rid: img.to_dict() for rid, img in before.rows(table).items()},
                {rid: img.to_dict() for rid, img in after.rows(table).items()},
            )

    def test_next_statement_starts_from_original_state(self):
        db = self.make_db()
        failed = db.execute(sa.Update(self.parent, 1, {"id": "P2"}))
        self.assertFalse(failed.committed)
        ok = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Update(self.child, 10, {"note": "after rollback"}),
            ]
        )
        self.assertTrue(ok.committed)
        self.assertEqual(ok.statement_id, "stmt-2")
        self.assertEqual(ok.before_version, 0)
        self.assertEqual(ok.after_version, 1)
        self.assertEqual(ok.transition("parent").change_for(1).before.value("id"), "P1")
        self.assertEqual(ok.transition("child").change_for(10).after.value("parent_id"), "P1X")
        self.assertEqual(ok.transition("child").change_for(10).after.value("note"), "after rollback")

    def test_failed_statement_publishes_no_transitions_for_any_table(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.child, 10, {"note": "would apply"}),
                sa.Update(self.parent, 1, {"id": "P2"}),
            ]
        )
        self.assertEqual(dict(result.transitions), {})
        self.assertFalse(result.transition("child"))
        self.assertFalse(result.transition("parent"))
        rows = {rid: img.to_dict() for rid, img in db.rows(self.child).items()}
        self.assertEqual(rows[10]["note"], "alpha")


if __name__ == "__main__":
    unittest.main()
