"""Tests for the three-way merge rules and conflict generation."""

from __future__ import annotations

import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import mergekit  # noqa: E402
from mergekit import (  # noqa: E402
    ColumnSpec,
    ForeignKey,
    Schema,
    TableSchema,
    build_merge_plan,
    merge_branches,
)


def simple_schema() -> Schema:
    return Schema((
        TableSchema(
            name="thing",
            columns=(
                ColumnSpec("code", nullable=False),
                ColumnSpec("name", nullable=True),
                ColumnSpec("a", nullable=True),
                ColumnSpec("b", nullable=True),
            ),
            business_key=("code",),
        ),
    ))


def kv_schema() -> Schema:
    return Schema((
        TableSchema(
            name="kv",
            columns=(
                ColumnSpec("k", nullable=False),
                ColumnSpec("a", nullable=True),
                ColumnSpec("b", nullable=True),
            ),
            business_key=("k",),
        ),
    ))


class MergeSemanticsTests(unittest.TestCase):
    def test_single_side_change_is_auto_carried(self) -> None:
        schema = simple_schema()
        baseline = {"thing": {"r1": {"code": "C1", "name": "old", "a": None, "b": None},
                              "r2": {"code": "C2", "name": "keep", "a": None, "b": None}}}
        left = {"thing": {"r1": {"code": "C1", "name": "new", "a": None, "b": None},
                          "r2": {"code": "C2", "name": "keep", "a": None, "b": None}}}
        right = copy.deepcopy(baseline)

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        self.assertEqual(report.feasible_count, 1)
        row = report.combinations[0].database.tables["thing"]["r1"]
        self.assertEqual(row["name"], "new")
        self.assertEqual(row["code"], "C1")
        self.assertEqual(report.combinations[0].database.tables["thing"]["r2"]["name"],
                         "keep")
        actions = {(rec.column, rec.action) for rec in report.plan.ledger}
        self.assertIn(("name", "auto_take_left"), actions)

    def test_both_sides_change_different_columns_are_merged(self) -> None:
        schema = kv_schema()
        baseline = {"kv": {"r1": {"k": "K", "a": "A0", "b": "B0"}}}
        left = {"kv": {"r1": {"k": "K", "a": "A1", "b": "B0"}}}
        right = {"kv": {"r1": {"k": "K", "a": "A0", "b": "B1"}}}

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        row = report.choose_sample().tables["kv"]["r1"]
        self.assertEqual(row, {"k": "K", "a": "A1", "b": "B1"})

    def test_both_sides_change_same_column_to_same_value(self) -> None:
        schema = kv_schema()
        baseline = {"kv": {"r1": {"k": "K", "a": "A0", "b": "B0"}}}
        left = {"kv": {"r1": {"k": "K", "a": "SAME", "b": "B0"}}}
        right = {"kv": {"r1": {"k": "K", "a": "SAME", "b": "B0"}}}

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        self.assertEqual(report.choose_sample().tables["kv"]["r1"]["a"], "SAME")

    def test_same_column_different_values_creates_two_option_conflict(self) -> None:
        schema = kv_schema()
        baseline = {"kv": {"r1": {"k": "K", "a": "A0", "b": "B0"}}}
        left = {"kv": {"r1": {"k": "K", "a": "L", "b": "B0"}}}
        right = {"kv": {"r1": {"k": "K", "a": "R", "b": "B0"}}}

        plan = build_merge_plan(schema, baseline, left, right)
        self.assertEqual(len(plan.conflicts), 1)
        conflict = plan.conflicts[0]
        self.assertEqual(conflict.kind, "column_value")
        self.assertEqual(conflict.column, "a")
        self.assertEqual(conflict.id, "kv.r1.a")
        self.assertEqual([o.id for o in conflict.options], ["left", "right"])
        self.assertEqual([o.value for o in conflict.options], ["L", "R"])

        report = merge_branches(schema, baseline, left, right)
        self.assertTrue(report.feasible)
        self.assertEqual(report.leaves_examined, 2)
        self.assertEqual(report.feasible_count, 2)
        self.assertEqual(report.viable_values()["kv.r1.a"], ["L", "R"])
        chosen_values = {combo.choice_values["kv.r1.a"] for combo in report.combinations}
        self.assertEqual(chosen_values, {"L", "R"})

    def test_both_sides_delete_row_is_clean_removal(self) -> None:
        schema = simple_schema()
        baseline = {"thing": {
            "r1": {"code": "C1", "name": "gone", "a": None, "b": None},
            "r2": {"code": "C2", "name": "stay", "a": None, "b": None},
        }}
        left = {"thing": {"r2": baseline["thing"]["r2"]}}
        right = {"thing": {"r2": baseline["thing"]["r2"]}}

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        rows = report.choose_sample().tables["thing"]
        self.assertNotIn("r1", rows)
        self.assertIn("r2", rows)

    def test_one_side_deletes_other_unchanged_auto_deletes(self) -> None:
        schema = simple_schema()
        row = {"code": "C1", "name": "x", "a": None, "b": None}
        baseline = {"thing": {"r1": row}}
        left = {"thing": {}}  # left deletes
        right = {"thing": {"r1": copy.deepcopy(row)}}  # right untouched

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        self.assertEqual(report.choose_sample().tables["thing"], {})

    def test_delete_vs_update_conflict_fk_prunes_delete_option(self) -> None:
        schema = Schema((
            TableSchema(name="dept", columns=(
                ColumnSpec("dcode", nullable=False),
                ColumnSpec("dname", nullable=True),
            ), business_key=("dcode",)),
            TableSchema(name="emp", columns=(
                ColumnSpec("eno", nullable=False),
                ColumnSpec("dcode", nullable=False),
            ), business_key=("eno",),
                foreign_keys=(ForeignKey(("dcode",), "dept", ("dcode",)),)),
        ))
        baseline = {
            "dept": {"d1": {"dcode": "D1", "dname": "Dept"}},
            "emp": {"e1": {"eno": "E1", "dcode": "D1"}},
        }
        left = {"dept": {}, "emp": copy.deepcopy(baseline["emp"])}  # delete d1
        right = {
            "dept": {"d1": {"dcode": "D1", "dname": "Renamed"}},  # modify d1
            "emp": copy.deepcopy(baseline["emp"]),
        }

        report = merge_branches(schema, baseline, left, right)
        self.assertEqual(len(report.conflicts), 1)
        conflict = report.conflicts[0]
        self.assertEqual(conflict.kind, "delete_vs_update")
        self.assertEqual([o.id for o in conflict.options], ["delete", "update"])
        delete_opt, update_opt = conflict.options
        self.assertTrue(delete_opt.deleted)
        self.assertEqual(delete_opt.source, "left")
        self.assertFalse(update_opt.deleted)
        self.assertEqual(update_opt.source, "right")

        # Deleting d1 leaves emp.e1 referencing missing D1 -> infeasible;
        # keeping the right-side update is the only extendable choice.
        self.assertTrue(report.feasible)
        self.assertEqual(report.feasible_count, 1)
        analysis = report.conflict_analyses[0]
        self.assertEqual(analysis.viable_option_ids, ("update",))
        sample_dept = report.choose_sample().tables["dept"]
        self.assertEqual(sample_dept["d1"]["dname"], "Renamed")
        self.assertEqual(report.choose_sample().tables["emp"]["e1"]["dcode"], "D1")

    def test_delete_update_sources_are_symmetric(self) -> None:
        schema = Schema((
            TableSchema(name="p", columns=(ColumnSpec("code", nullable=False),
                                           ColumnSpec("note", nullable=True)),
                        business_key=("code",)),
        ))
        baseline = {"p": {"p1": {"code": "P1", "note": "base"}}}
        left = {"p": {"p1": {"code": "P1", "note": "left-edit"}}}  # left updates
        right = {"p": {}}  # right deletes

        report = merge_branches(schema, baseline, left, right)
        conflict = report.conflicts[0]
        self.assertEqual(conflict.kind, "delete_vs_update")
        by_id = {o.id: o for o in conflict.options}
        self.assertTrue(by_id["delete"].deleted)
        self.assertEqual(by_id["delete"].source, "right")
        self.assertEqual(by_id["update"].source, "left")
        self.assertEqual(by_id["update"].row_values["note"], "left-edit")
        # No constraints beyond the business key: both choices are feasible.
        self.assertEqual(report.feasible_count, 2)
        values = report.viable_values()[conflict.id]
        self.assertEqual(len(values), 2)
        self.assertIn(None, values)  # delete option -> row absent
        self.assertIn({"code": "P1", "note": "left-edit"}, values)  # keep update

    def test_inserted_rows_from_each_side_are_carried(self) -> None:
        schema = kv_schema()
        baseline = {"kv": {"r0": {"k": "K0", "a": "0", "b": "0"}}}
        left = {"kv": {
            "r0": {"k": "K0", "a": "0", "b": "0"},
            "nL": {"k": "KL", "a": "L", "b": None},
        }}
        right = {"kv": {
            "r0": {"k": "K0", "a": "0", "b": "0"},
            "nR": {"k": "KR", "a": "R", "b": None},
        }}

        report = merge_branches(schema, baseline, left, right)

        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        rows = report.choose_sample().tables["kv"]
        self.assertEqual(set(rows), {"r0", "nL", "nR"})
        self.assertEqual(rows["nL"]["a"], "L")
        self.assertEqual(rows["nR"]["a"], "R")

    def test_same_stable_id_inserted_differently_is_row_choice_conflict(self) -> None:
        schema = kv_schema()
        baseline = {"kv": {}}
        left = {"kv": {"x1": {"k": "K1", "a": "L", "b": None}}}
        right = {"kv": {"x1": {"k": "K2", "a": "R", "b": None}}}

        report = merge_branches(schema, baseline, left, right)
        self.assertEqual(len(report.conflicts), 1)
        conflict = report.conflicts[0]
        self.assertEqual(conflict.kind, "insert_collision")
        self.assertEqual([o.id for o in conflict.options], ["left", "right"])
        self.assertTrue(report.feasible)
        self.assertEqual(report.feasible_count, 2)
        chosen_keys = {
            combo.database.tables["kv"]["x1"]["k"] for combo in report.combinations
        }
        self.assertEqual(chosen_keys, {"K1", "K2"})

    def test_input_snapshots_are_never_mutated(self) -> None:
        from canonical_fixture import canonical_schema, canonical_snapshots

        base, left, right = canonical_snapshots()
        base_copy = copy.deepcopy(base)
        left_copy = copy.deepcopy(left)
        right_copy = copy.deepcopy(right)
        report = merge_branches(canonical_schema(), base, left, right)
        self.assertTrue(report.feasible)
        self.assertEqual(base, base_copy)
        self.assertEqual(left, left_copy)
        self.assertEqual(right, right_copy)


if __name__ == "__main__":
    unittest.main(verbosity=2)
