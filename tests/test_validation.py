"""Schema/input validation and operation-level error handling."""

from __future__ import annotations

import unittest

import stmt_audit as sa

from support import initial_rows, make_schema


def fine_rows():
    return {
        "parent": {1: {"id": "P1", "name": "one"}},
        "child": {10: {"id": "C1", "parent_id": "P1", "note": "a"}},
    }


class TestSchemaValidation(unittest.TestCase):
    def test_child_without_foreign_key_is_rejected(self):
        parent, _ = make_schema()
        plain = sa.Table("orphan", columns=("id",), key_columns=("id",))
        with self.assertRaises(sa.TableConfigError):
            sa.Database(parent, plain, rows=None)

    def test_mismatched_parent_is_rejected(self):
        parent, _ = make_schema()
        other = sa.Table("other", columns=("id", "name"), key_columns=("id",))
        child = sa.Table(
            name="child",
            columns=("id", "parent_id", "note"),
            key_columns=("id",),
            foreign_key=sa.ForeignKey(("parent_id",), ("id",)),
            parent=other,
        )
        with self.assertRaises(sa.TableConfigError):
            sa.Database(parent, child, rows=None)

    def test_foreign_key_shape_errors(self):
        with self.assertRaises(sa.TableConfigError):
            sa.ForeignKey(("a", "b"), ("x",))
        with self.assertRaises(sa.TableConfigError):
            sa.ForeignKey(("a",), ("x", "y"))

    def test_key_column_must_be_a_column(self):
        with self.assertRaises(sa.TableConfigError):
            sa.Table("t", columns=("id",), key_columns=("missing",))

    def test_row_id_column_may_not_be_a_business_column(self):
        with self.assertRaises(sa.TableConfigError):
            sa.Table("t", columns=("id", "__row_id"), key_columns=("id",))

    def test_initial_rows_must_be_complete(self):
        parent, child = make_schema()
        with self.assertRaises(sa.TableConfigError):
            sa.Database(
                parent, child,
                rows={"parent": {1: {"id": "P1"}}, "child": {}},
            )

    def test_initial_rows_reject_unknown_columns(self):
        parent, child = make_schema()
        with self.assertRaises(sa.TableConfigError):
            sa.Database(
                parent, child,
                rows={"parent": {1: {"id": "P1", "name": "n", "typo": 1}}, "child": {}},
            )

    def test_initial_rows_must_satisfy_constraints(self):
        parent, child = make_schema()
        with self.assertRaises(sa.TableConfigError) as ctx:
            sa.Database(
                parent, child,
                rows={
                    "parent": {1: {"id": "P1", "name": "a"}, 2: {"id": "P1", "name": "b"}},
                    "child": {},
                },
            )
        self.assertIn("UNIQUE", str(ctx.exception))

        with self.assertRaises(sa.TableConfigError) as ctx:
            sa.Database(
                parent, child,
                rows={"parent": {}, "child": {10: {"id": "C", "parent_id": "ghost", "note": "x"}}},
            )
        self.assertIn("FOREIGN_KEY", str(ctx.exception))

    def test_duplicate_initial_row_ids_rejected(self):
        parent, child = make_schema()
        with self.assertRaises(sa.TableConfigError):
            sa.Database(
                parent, child,
                rows={"parent": [{**{"id": "P1", "name": "a"}, "__row_id": 1},
                                 {**{"id": "P2", "name": "b"}, "__row_id": 1}]},
            )

    def test_initial_rows_accept_row_lists_with_row_id(self):
        parent, child = make_schema()
        db = sa.Database(
            parent, child,
            rows={
                "parent": [
                    {"__row_id": 1, "id": "P1", "name": "one"},
                    {"__row_id": 2, "id": "P2", "name": "two"},
                ],
                "child": [{"__row_id": 10, "id": "C1", "parent_id": "P1", "note": "a"}],
            },
        )
        self.assertEqual(sorted(db.rows("parent")), [1, 2])
        self.assertEqual(db.row("child", 10).value("id"), "C1")

    def test_table_keyed_rows_are_accepted(self):
        parent, child = make_schema()
        rows = initial_rows()
        db = sa.Database(
            parent, child,
            rows={parent: rows["parent"], child: rows["child"]},
        )
        self.assertEqual(db.version, 0)
        self.assertEqual(sorted(db.rows("parent")), [1, 2, 3])


class TestOperationValidation(unittest.TestCase):
    def setUp(self):
        parent, child = make_schema()
        self.db = sa.Database(parent, child, rows=fine_rows())
        self.parent, self.child = parent, child

    def test_missing_row_is_a_statement_failure_not_an_exception(self):
        result = self.db.execute(sa.Update(self.child, 999, {"note": "x"}))
        self.assertFalse(result.committed)
        self.assertEqual(result.violations[0].kind, "INVALID_OPERATION")
        self.assertEqual(result.violations[0].row_ids, (999,))
        self.assertEqual(self.db.version, 0)

    def test_unknown_column_is_rejected(self):
        result = self.db.execute(sa.Update(self.child, 10, {"colour": "red"}))
        self.assertFalse(result.committed)
        self.assertEqual(result.violations[0].kind, "INVALID_OPERATION")
        self.assertEqual(result.violations[0].columns, ("colour",))

    def test_primary_key_columns_are_still_business_columns(self):
        result = self.db.execute(sa.Update(self.child, 10, {"id": "C1X"}))
        self.assertTrue(result.committed)
        self.assertEqual(self.db.row(self.child, 10).value("id"), "C1X")

    def test_unknown_table_is_rejected(self):
        result = self.db.execute(sa.Update("ghost", 10, {"note": "x"}))
        self.assertFalse(result.committed)
        self.assertEqual(result.violations[0].kind, "INVALID_OPERATION")
        self.assertIn("ghost", result.violations[0].detail)

    def test_delete_twice_in_one_statement_fails(self):
        result = self.db.execute([sa.Delete(self.child, 10), sa.Delete(self.child, 10)])
        self.assertFalse(result.committed)
        self.assertEqual(len(result.violations), 1)
        self.assertEqual(self.db.row(self.child, 10).value("note"), "a")

    def test_update_deleted_row_in_one_statement_fails(self):
        result = self.db.execute(
            [sa.Delete(self.child, 10), sa.Update(self.child, 10, {"note": "x"})]
        )
        self.assertFalse(result.committed)

    def test_empty_statement_commits_with_no_changes(self):
        result = self.db.execute([])
        self.assertTrue(result.committed)
        self.assertEqual(len(result.transition("parent").changes), 0)
        self.assertEqual(len(result.transition("child").changes), 0)
        self.assertEqual(result.after_version, 1)

    def test_statement_id_must_be_non_empty(self):
        with self.assertRaises(ValueError):
            self.db.execute([], statement_id="")

    def test_delete_child_then_parent_in_one_statement(self):
        result = self.db.execute([sa.Delete(self.child, 10), sa.Delete(self.parent, 1)])
        self.assertTrue(result.committed, msg=result.violations)
        self.assertIsNone(self.db.row(self.child, 10))
        self.assertIsNone(self.db.row(self.parent, 1))


if __name__ == "__main__":
    unittest.main()
