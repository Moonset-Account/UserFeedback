"""End-to-end example used by the README; also a smoke test."""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, ".")

import stmt_audit as sa

from support import FixtureTestCase


def run_example():
    parent = sa.Table(
        "parent",
        columns=("id", "name"),
        key_columns=("id",),
        row_id_column="rid",
    )
    child = sa.Table.child_of(
        parent,
        name="child",
        columns=("id", "parent_id", "note"),
        key_columns=("id",),
        fk_columns=("parent_id",),
        row_id_column="rid",
    )
    db = sa.Database(
        parent,
        child,
        rows={
            "parent": [
                {"rid": 1, "id": "P1", "name": "one"},
                {"rid": 2, "id": "P2", "name": "two"},
            ],
            "child": [
                {"rid": 10, "id": "C1", "parent_id": "P1", "note": "a"},
                {"rid": 11, "id": "C2", "parent_id": "P2", "note": "b"},
            ],
        },
    )
    return db, parent, child


class TestRowIdColumn(unittest.TestCase):
    def test_custom_row_id_column_is_used_for_alignment(self):
        db, parent, child = run_example()
        result = db.execute(sa.Update(parent, 1, {"id": "P1x"}))
        self.assertTrue(result.committed)
        self.assertEqual(sorted(db.rows(child)), [10, 11])
        self.assertEqual(db.row(child, 10).to_dict()["parent_id"], "P1x")
        change = result.transition(child).change_for(10)
        self.assertEqual(change.before.to_dict(), {"id": "C1", "parent_id": "P1", "note": "a"})
        self.assertEqual(change.after.to_dict(), {"id": "C1", "parent_id": "P1x", "note": "a"})

    def test_row_dict_missing_row_id_column_rejected(self):
        parent = sa.Table("p", columns=("id",), key_columns=("id",), row_id_column="rid")
        child = sa.Table.child_of(
            parent, name="c", columns=("id", "pid"), key_columns=("id",), fk_columns=("pid",),
            row_id_column="rid",
        )
        with self.assertRaises(sa.TableConfigError):
            sa.Database(parent, child, rows={"p": [{"id": "P1"}]})


class TestReadmeExample(unittest.TestCase):
    def test_readme_swap_example(self):
        db, parent, child = run_example()
        result = db.execute(
            [
                sa.Update(parent, 1, {"id": "P2"}),
                sa.Update(parent, 2, {"id": "P1"}),
            ]
        )
        self.assertTrue(result.committed)
        self.assertEqual(db.row(child, 10).to_dict()["parent_id"], "P2")
        self.assertEqual(db.row(child, 11).to_dict()["parent_id"], "P1")
        self.assertEqual(
            [c.row_id for c in result.transition(child).changes], [10, 11]
        )


if __name__ == "__main__":
    unittest.main()
