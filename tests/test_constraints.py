"""Unit tests for NOT NULL, composite unique and business-key FK checks."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from mergekit import (  # noqa: E402
    ColumnSpec,
    Database,
    ForeignKey,
    Schema,
    SchemaError,
    TableSchema,
    check_database,
)


def schema_with_orders() -> Schema:
    return Schema((
        TableSchema(
            name="dept",
            columns=(
                ColumnSpec("dcode", nullable=False),
                ColumnSpec("dname", nullable=True),
            ),
            business_key=("dcode",),
        ),
        TableSchema(
            name="order_line",
            columns=(
                ColumnSpec("order_no", nullable=False),
                ColumnSpec("line_no", nullable=False),
                ColumnSpec("dept_code", nullable=False),
                ColumnSpec("note", nullable=True),
            ),
            business_key=("order_no", "line_no"),
            unique_keys=(("order_no", "line_no"),),
            foreign_keys=(
                ForeignKey(("dept_code",), "dept", ("dcode",)),
            ),
        ),
    ))


def db_from(tables: dict) -> Database:
    return Database(tables)


class ConstraintTests(unittest.TestCase):
    def test_valid_database_has_no_violations(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": "Eng"}},
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": "D1", "note": None},
            },
        })
        self.assertEqual(check_database(schema, db), [])

    def test_not_null_violation_is_reported_with_row(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": None}},  # dname nullable -> ok
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": "D1",
                        "note": None},
                "l2": {"order_no": "O2", "line_no": 2, "dept_code": None,
                        "note": None},  # dept_code NOT NULL -> violation
            },
        })
        violations = check_database(schema, db)
        nn = [v for v in violations if v.kind == "not_null"]
        self.assertEqual(len(nn), 1)
        self.assertEqual(nn[0].constraint_id, "not_null:order_line.dept_code")
        self.assertEqual(nn[0].rids, ("l2",))

    def test_composite_unique_duplicate_is_reported(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": None}},
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": "D1", "note": None},
                "l2": {"order_no": "O1", "line_no": 1, "dept_code": "D1", "note": None},
            },
        })
        violations = check_database(schema, db)
        uniq = [v for v in violations if v.kind == "unique"
                and v.constraint_id == "unique:order_line(order_no,line_no)"]
        self.assertEqual(len(uniq), 1)
        self.assertEqual(set(uniq[0].rids), {"l1", "l2"})
        self.assertEqual(uniq[0].key_values, (("O1", 1),))

    def test_business_key_implicit_unique(self) -> None:
        schema = Schema((
            TableSchema(name="t", columns=(ColumnSpec("code", nullable=False),),
                        business_key=("code",)),
        ))
        db = db_from({"t": {"r1": {"code": "X"}, "r2": {"code": "X"}}})
        violations = check_database(schema, db)
        ids = {v.constraint_id for v in violations if v.kind == "unique"}
        self.assertIn("unique:t(code)", ids)

    def test_null_key_components_do_not_collide_in_unique(self) -> None:
        schema = Schema((
            TableSchema(name="t", columns=(
                ColumnSpec("a", nullable=True), ColumnSpec("b", nullable=True)),
                unique_keys=(("a", "b"),)),
        ))
        db = db_from({"t": {
            "r1": {"a": None, "b": 1},
            "r2": {"a": None, "b": 1},
        }})
        self.assertEqual([v for v in check_database(schema, db) if v.kind == "unique"], [])

    def test_foreign_key_missing_parent_reported(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": None}},
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": "D9", "note": None},
            },
        })
        violations = check_database(schema, db)
        fk = [v for v in violations if v.kind == "foreign_key"]
        self.assertEqual(len(fk), 1)
        self.assertEqual(fk[0].constraint_id,
                         "fk:order_line(dept_code)->dept(dcode)")
        self.assertEqual(fk[0].key_values, (("D9",),))

    def test_null_foreign_key_is_skipped(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": None}},
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": None, "note": None},
            },
        })
        # dept_code is NOT NULL in this schema, so a not-null violation is
        # expected, but no FK violation (SQL MATCH SIMPLE semantics).
        violations = check_database(schema, db)
        self.assertTrue(any(v.kind == "not_null" for v in violations))
        self.assertFalse(any(v.kind == "foreign_key" for v in violations))

    def test_all_violations_are_collected(self) -> None:
        schema = schema_with_orders()
        db = db_from({
            "dept": {"d1": {"dcode": "D1", "dname": None},
                     "d2": {"dcode": "D1", "dname": None}},  # unique BK dup
            "order_line": {
                "l1": {"order_no": "O1", "line_no": 1, "dept_code": "NOPE",
                        "note": None},  # FK break
                "l2": {"order_no": "O1", "line_no": 1, "dept_code": "D1",
                        "note": None},  # composite dup with l1? l1 key differs
            },
        })
        violations = check_database(schema, db)
        kinds = {v.kind for v in violations}
        self.assertIn("unique", kinds)
        self.assertIn("foreign_key", kinds)

    def test_schema_rejects_fk_target_that_is_not_unique_key(self) -> None:
        with self.assertRaises(SchemaError):
            Schema((
                TableSchema(name="p", columns=(ColumnSpec("code"), ColumnSpec("x"))),
                # no business_key / unique key covering code
                TableSchema(name="c", columns=(ColumnSpec("pcode"),),
                            foreign_keys=(ForeignKey(("pcode",), "p", ("code",)),)),
            ))

    def test_schema_rejects_unknown_referenced_table(self) -> None:
        with self.assertRaises(SchemaError):
            Schema((
                TableSchema(name="c", columns=(ColumnSpec("x"),),
                            foreign_keys=(ForeignKey(("x",), "ghost", ("y",)),)),
            ))

    def test_schema_rejects_unknown_column_in_unique_key(self) -> None:
        with self.assertRaises(SchemaError):
            TableSchema(name="t", columns=(ColumnSpec("a"),),
                        unique_keys=(("a", "nope"),))


if __name__ == "__main__":
    unittest.main(verbosity=2)
