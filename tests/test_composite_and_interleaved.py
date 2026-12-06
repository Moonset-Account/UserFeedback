"""Composite keys, interleaved statements, and rollback of cascades."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import FixtureTestCase


def composite_db():
    parent = sa.Table(
        "region_parent", columns=("region", "pid", "label"), key_columns=("region", "pid")
    )
    child = sa.Table.child_of(
        parent,
        name="region_child",
        columns=("region", "cid", "parent_region", "parent_pid", "note"),
        key_columns=("region", "cid"),
        fk_columns=("parent_region", "parent_pid"),
    )
    rows = {
        "region_parent": {
            1: {"region": "EU", "pid": "A", "label": "one"},
            2: {"region": "EU", "pid": "B", "label": "two"},
            3: {"region": "US", "pid": "A", "label": "three"},
        },
        "region_child": {
            10: {"region": "EU", "cid": "C1", "parent_region": "EU", "parent_pid": "A", "note": "a"},
            11: {"region": "EU", "cid": "C2", "parent_region": "EU", "parent_pid": "B", "note": "b"},
            12: {"region": "US", "cid": "C3", "parent_region": "US", "parent_pid": "A", "note": "c"},
        },
    }
    return parent, child, sa.Database(parent, child, rows=rows)


class TestCompositeKeys(unittest.TestCase):
    def test_second_key_column_rename_cascades_both_fk_columns(self):
        parent, child, db = composite_db()
        result = db.execute(sa.Update(parent, 1, {"pid": "A2"}))
        self.assertTrue(result.committed, msg=result.violations)
        change = result.transition(child.name).change_for(10)
        self.assertEqual(change.after.to_dict()["parent_pid"], "A2")
        self.assertEqual(change.after.to_dict()["parent_region"], "EU")
        self.assertEqual(change.causes, {"cascade"})
        # Row 12 shares the pid "A" in another region and must stay put.
        self.assertFalse(result.transition(child.name).has_row(12))
        self.assertEqual(db.row(child, 12).value("parent_pid"), "A")

    def test_composite_key_swap_across_regions(self):
        parent, child, db = composite_db()
        result = db.execute(
            [
                sa.Update(parent, 1, {"region": "X", "pid": "Q"}),
                sa.Update(parent, 3, {"region": "Y", "pid": "Q"}),
            ]
        )
        self.assertTrue(result.committed, msg=result.violations)
        self.assertEqual(db.row(parent, 1).to_dict(), {"region": "X", "pid": "Q", "label": "one"})
        self.assertEqual(db.row(child, 10).to_dict()["parent_region"], "X")
        self.assertEqual(db.row(child, 12).to_dict()["parent_region"], "Y")

    def test_composite_duplicate_rejected(self):
        parent, child, db = composite_db()
        # Only one half of the key collides: ("EU", "A") already exists.
        result = db.execute(sa.Update(parent, 3, {"region": "EU"}))
        self.assertFalse(result.committed)
        violation = result.violations[0]
        self.assertEqual(violation.kind, "UNIQUE")
        self.assertEqual(violation.columns, ("region", "pid"))
        self.assertEqual(sorted(violation.row_ids), [1, 3])


class TestInterleavedStatements(FixtureTestCase):
    def test_statement_chain_keeps_row_alignment(self):
        db = self.make_db()
        first = db.execute([sa.Update(self.parent, 1, {"id": "P1a"})])
        second = db.execute([sa.Update(self.parent, 1, {"id": "P1b"})])
        third = db.execute([sa.Update(self.parent, 1, {"id": "P1c"})])

        self.assertEqual(first.transition("child").change_for(10).before.value("parent_id"), "P1")
        self.assertEqual(first.transition("child").change_for(10).after.value("parent_id"), "P1a")
        self.assertEqual(second.transition("child").change_for(10).before.value("parent_id"), "P1a")
        self.assertEqual(second.transition("child").change_for(10).after.value("parent_id"), "P1b")
        self.assertEqual(third.transition("child").change_for(10).before.value("parent_id"), "P1b")
        self.assertEqual(third.transition("child").change_for(10).after.value("parent_id"), "P1c")
        self.assertEqual(db.row(self.child, 10).value("parent_id"), "P1c")
        # Each transition's before image equals the previous statement's after image.
        for name in ("parent", "child"):
            self.assertEqual(
                second.transition(name).before[1 if name == "parent" else 10].values,
                first.transition(name).after[1 if name == "parent" else 10].values,
            )

    def test_rollback_of_a_would_be_cascade_leaves_no_residue(self):
        db = self.make_db()
        result = db.execute(
            [
                sa.Update(self.parent, 1, {"id": "P1X"}),
                sa.Update(self.child, 10, {"parent_id": "missing"}),
            ]
        )
        self.assertFalse(result.committed)
        self.assertEqual(dict(result.transitions), {})
        self.assertEqual(db.row(self.parent, 1).value("id"), "P1")
        self.assertEqual([img.to_dict() for _, img in sorted(db.rows(self.child).items())],
                         [{"id": "C1", "parent_id": "P1", "note": "alpha"},
                          {"id": "C2", "parent_id": "P1", "note": "beta"},
                          {"id": "C3", "parent_id": "P3", "note": "gamma"}])

        # The next statement sees P1, not P1X, and cascades from P1 only.
        ok = db.execute(sa.Update(self.parent, 1, {"id": "P1Y"}))
        self.assertTrue(ok.committed)
        self.assertEqual(ok.transition("child").change_for(10).before.value("parent_id"), "P1")
        self.assertEqual(ok.transition("child").change_for(10).after.value("parent_id"), "P1Y")

    def test_two_swaps_across_two_statements(self):
        db = self.make_db()
        first = db.execute(
            [sa.Update(self.parent, 1, {"id": "P2"}), sa.Update(self.parent, 2, {"id": "P1"})]
        )
        second = db.execute(
            [sa.Update(self.parent, 1, {"id": "P1"}), sa.Update(self.parent, 2, {"id": "P2"})]
        )
        self.assertTrue(first.committed)
        self.assertTrue(second.committed, msg=second.violations)
        self.assertEqual(db.row(self.parent, 1).value("id"), "P1")
        self.assertEqual(db.row(self.child, 10).value("parent_id"), "P1")
        self.assertEqual(db.row(self.child, 11).value("parent_id"), "P1")
        # Second statement starts from the swapped state, so child 11 is the one
        # whose FK moves back.
        self.assertEqual(second.transition("child").change_for(10).before.value("parent_id"), "P2")
        self.assertEqual(second.transition("child").change_for(10).after.value("parent_id"), "P1")


if __name__ == "__main__":
    unittest.main()
