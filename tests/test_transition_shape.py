"""Row-content details of the transition tables and statement bookkeeping."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import FixtureTestCase


class TestNetEffect(FixtureTestCase):
    def test_value_set_and_restored_is_not_an_affected_row(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.child, 10, {"note": "temp"}),
                sa.Update(self.child, 10, {"note": "alpha"}),
            ]
        )
        self.assertTrue(result.committed)
        self.assertFalse(result.transition("child").has_row(10))
        self.assertEqual(len(result.transition("child").changes), 0)

    def test_key_renamed_and_restored_is_not_an_affected_row(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P9"}),
                sa.Update(self.parent, 1, {"id": "P1"}),
            ]
        )
        self.assertTrue(result.committed)
        self.assertEqual(len(result.transition("parent").changes), 0)
        self.assertEqual(len(result.transition("child").changes), 0)

    def test_child_moved_to_key_created_in_same_statement(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 2, {"id": "P3x"}),
                sa.Update(self.child, 10, {"parent_id": "P3x"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        row10 = result.transition("child").change_for(10)
        self.assertEqual(row10.before.value("parent_id"), "P1")
        self.assertEqual(row10.after.value("parent_id"), "P3x")
        self.assertEqual(row10.causes, {"user"})

    def test_child_moved_to_start_key_of_renamed_parent(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 2, {"id": "P2x"}),
                sa.Update(self.child, 10, {"parent_id": "P2"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        row10 = result.transition("child").change_for(10)
        self.assertEqual(row10.after.value("parent_id"), "P2x")
        self.assertEqual(row10.causes, {"user", "cascade"})


class TestTransitionShape(FixtureTestCase):
    def test_before_and_after_align_on_row_id(self):
        db = self.make_db()
        result = db.execute([sa.Update(self.parent, 1, {"id": "P1X"})])
        child = result.transition("child")
        self.assertEqual(set(child.before), set(child.after))
        self.assertEqual(set(child.before), {10, 11})
        for row_id in child.before:
            self.assertEqual(child.before[row_id].row_id, row_id)
            self.assertEqual(child.after[row_id].row_id, row_id)
            self.assertEqual(child.changes_by_row_id[row_id].row_id, row_id)

    def test_row_ids_tuple_matches_changes(self):
        db = self.make_db()
        result = db.execute([sa.Update(self.child, 10, {"note": "x"}), sa.Delete(self.child, 12)])
        child = result.transition("child")
        self.assertEqual(child.row_ids, tuple(change.row_id for change in child.changes))
        self.assertEqual(set(child.row_ids), {10, 12})
        self.assertEqual(child.is_deleted(12), True)
        self.assertNotIn(12, child.after)
        self.assertIn(12, child.before)

    def test_transition_deep_copies_protect_database_state(self):
        db = self.make_db()
        rows = {"parent": {1: {"id": "P1", "name": ["one"]}}, "child": {}}
        db = self.make_db(rows)
        result = db.execute(sa.Update(self.parent, 1, {"name": ["ONE"]}))
        # The history is read-only at the mapping level...
        with self.assertRaises(TypeError):
            result.transition("parent").after[1].values["name"] = "hacked"
        # ...and the mutable value inside is a deep copy, not aliased.
        result.transition("parent").after[1].values["name"].append("mutated")
        self.assertEqual(db.row(self.parent, 1).value("name"), ["ONE"])

    def test_result_to_dict_is_json_friendly(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 1, {"name": "uno"}))
        payload = result.to_dict()
        self.assertEqual(payload["transitions"]["parent"]["rows"][0]["before"],
                         {"id": "P1", "name": "one"})
        self.assertEqual(payload["transitions"]["parent"]["rows"][0]["causes"], ["user"])
        self.assertEqual(payload["committed"], True)

    def test_delete_parent_and_children_in_one_statement(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Delete(self.child, 10),
                sa.Delete(self.child, 11),
                sa.Delete(self.parent, 1),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        parent_change = result.transition("parent").change_for(1)
        self.assertIsNone(parent_change.after)
        self.assertEqual(parent_change.causes, {"user"})
        self.assertEqual(result.transition("child").after, {})

    def test_untouched_children_absent_from_parent_rename(self):
        db = self.make_db()
        result = db.execute(sa.Update(self.parent, 3, {"id": "P3x"}))
        child = result.transition("child")
        self.assertEqual(set(child.row_ids), {12})
        self.assertFalse(child.has_row(10))
        self.assertFalse(child.has_row(11))


if __name__ == "__main__":
    unittest.main()
