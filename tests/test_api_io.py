"""Public API, record I/O, nullable boundary and atomic multi-table tests."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from mergekit import (  # noqa: E402
    Database,
    ColumnSpec,
    ForeignKey,
    Schema,
    TableSchema,
    database_from_records,
    merge_branches,
    publish_version,
    records_from_database,
)


class ApiAndIoTests(unittest.TestCase):
    def test_record_form_separates_stable_rid_from_business_key(self) -> None:
        records = {
            "dept": [
                {"_rid": "stable-1", "dcode": "D1", "dname": "Eng"},
                {"_rid": "stable-2", "dcode": "D2", "dname": "Sales"},
            ],
        }
        nested = database_from_records(records)
        self.assertEqual(set(nested["dept"]), {"stable-1", "stable-2"})
        self.assertNotIn("_rid", nested["dept"]["stable-1"])
        self.assertEqual(nested["dept"]["stable-1"]["dcode"], "D1")

        schema = Schema((
            TableSchema(
                name="dept",
                columns=(ColumnSpec("dcode", nullable=False),
                         ColumnSpec("dname", nullable=True)),
                business_key=("dcode",)),
        ))
        baseline = nested
        left = {
            "dept": {
                "stable-1": {"dcode": "D1", "dname": "Engineering"},
                "stable-2": {"dcode": "D2", "dname": "Sales"},
            }
        }
        right = baseline
        report = merge_branches(schema, baseline, left, right)
        self.assertTrue(report.feasible)
        back = records_from_database(report.choose_sample())
        self.assertEqual(back["dept"][0]["_rid"], "stable-1")
        self.assertEqual(back["dept"][0]["dname"], "Engineering")

    def test_merge_accepts_database_instances(self) -> None:
        schema = Schema((
            TableSchema(name="t", columns=(ColumnSpec("code", nullable=False),
                                           ColumnSpec("v", nullable=True)),
                        business_key=("code",)),
        ))
        base = Database({"t": {"r1": {"code": "C", "v": "a"}}})
        left = Database({"t": {"r1": {"code": "C", "v": "b"}}})
        right = base.copy()
        report = merge_branches(schema, base, left, right)
        self.assertTrue(report.feasible)
        self.assertEqual(report.choose_sample().tables["t"]["r1"]["v"], "b")

    def test_unknown_input_table_is_rejected(self) -> None:
        schema = Schema((
            TableSchema(name="t", columns=(ColumnSpec("code", nullable=False),),
                        business_key=("code",)),
        ))
        with self.assertRaises(Exception):
            merge_branches(schema, {"ghost": {}}, {"ghost": {}}, {"ghost": {}})

    def test_not_null_conflict_option_with_null_is_pruned(self) -> None:
        # Both sides change the NOT NULL column ``name`` from "base"; the left
        # supplies a real value, the right supplies NULL.  Only the non-null
        # option can extend to a feasible database.
        schema = Schema((
            TableSchema(
                name="person",
                columns=(ColumnSpec("pid", nullable=False),
                         ColumnSpec("name", nullable=False)),
                business_key=("pid",),
            ),
        ))
        baseline = {"person": {"p1": {"pid": "P1", "name": "base"}}}
        left = {"person": {"p1": {"pid": "P1", "name": "ok"}}}
        right = {"person": {"p1": {"pid": "P1", "name": None}}}

        report = merge_branches(schema, baseline, left, right)
        self.assertEqual(report.leaves_examined, 2)
        self.assertTrue(report.feasible)
        self.assertEqual(report.feasible_count, 1)
        conflict_id = report.conflicts[0].id
        self.assertEqual(report.viable_values()[conflict_id], ["ok"])
        self.assertEqual(report.choose_sample().tables["person"]["p1"]["name"], "ok")

    def test_nullable_conflict_option_with_null_is_allowed(self) -> None:
        schema = Schema((
            TableSchema(
                name="person",
                columns=(ColumnSpec("pid", nullable=False),
                         ColumnSpec("nick", nullable=True)),
                business_key=("pid",),
            ),
        ))
        baseline = {"person": {"p1": {"pid": "P1", "nick": "base"}}}
        left = {"person": {"p1": {"pid": "P1", "nick": "keep"}}}
        right = {"person": {"p1": {"pid": "P1", "nick": None}}}

        report = merge_branches(schema, baseline, left, right)
        self.assertTrue(report.feasible)
        self.assertEqual(report.feasible_count, 2)
        values = report.viable_values()[report.conflicts[0].id]
        self.assertIn("keep", values)
        self.assertIn(None, values)

    def test_multi_table_queue_is_published_as_one_version(self) -> None:
        # Two independent conflicts in two tables; every sample must contain
        # BOTH tables and the feasibility verdict covers the whole queue.
        from canonical_fixture import canonical_schema, canonical_snapshots

        schema = canonical_schema()
        base, left, right = canonical_snapshots()
        report = merge_branches(schema, base, left, right)
        for combo in report.combinations:
            self.assertEqual(set(combo.database.tables), {"department", "employee"})
        # The report's top-level verdict is global, not per-table.
        self.assertTrue(report.feasible)
        self.assertEqual(len(report.conflicts), 2)

    def test_publish_version_helper(self) -> None:
        schema = Schema((
            TableSchema(name="t", columns=(ColumnSpec("code", nullable=False),
                                           ColumnSpec("v", nullable=True)),
                        business_key=("code",)),
        ))
        base = {"t": {"r1": {"code": "C", "v": "a"}}}
        left = {"t": {"r1": {"code": "C", "v": "b"}}}
        report = merge_branches(schema, base, left, base)
        published = publish_version(report)
        self.assertEqual(published.tables["t"]["r1"]["v"], "b")

        bad_schema = Schema((
            TableSchema(name="p", columns=(ColumnSpec("code", nullable=False)),
                        business_key=("code",)),
            TableSchema(name="c", columns=(ColumnSpec("pc", nullable=False)),
                        foreign_keys=(ForeignKey(("pc",), "p", ("code",)),)),
        ))
        bad_base = {"p": {"p1": {"code": "P1"}},
                    "c": {"c1": {"pc": "P1"}}}
        bad_left = {"p": {"p1": {"code": "P1"}},
                    "c": {"c1": {"pc": "PX"}}}
        bad_report = merge_branches(bad_schema, bad_base, bad_left, bad_base)
        self.assertFalse(bad_report.feasible)
        with self.assertRaises(ValueError):
            publish_version(bad_report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
