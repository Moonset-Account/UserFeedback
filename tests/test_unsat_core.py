"""Tests for the no-solution path: baseline retention and unsat-core localization."""

from __future__ import annotations

import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from mergekit import merge_branches  # noqa: E402
from canonical_fixture import (  # noqa: E402
    badge_unsat_fixture,
    fk_break_fixture,
    two_defect_fixture,
)


class UnsatCoreTests(unittest.TestCase):
    def test_fk_break_locates_constraint_and_change_and_retains_baseline(self) -> None:
        schema, baseline, left, right = fk_break_fixture()
        baseline_before = copy.deepcopy(baseline)

        report = merge_branches(schema, baseline, left, right)

        self.assertFalse(report.feasible)
        self.assertEqual(report.combinations, [])
        self.assertEqual(report.samples, [])
        self.assertEqual(report.leaves_examined, 1)

        core = report.unsat_core
        self.assertIsNotNone(core)
        assert core is not None
        minimal_ids = [c.constraint_id for c in core.minimal_constraint_core]
        self.assertEqual(minimal_ids, ["fk:emp(dcode)->dept(dcode)"])
        diag_ids = [c.constraint_id for c in core.constraint_items]
        self.assertIn("fk:emp(dcode)->dept(dcode)", diag_ids)

        change_ids = {c.change_id for c in core.change_items}
        self.assertIn("change:emp:e1", change_ids)
        e1_change = next(c for c in core.change_items if c.change_id == "change:emp:e1")
        self.assertEqual(e1_change.column, "dcode")
        self.assertEqual(e1_change.merged_value, {"dcode": "D9"})
        self.assertEqual(e1_change.baseline_value, {"dcode": "D1"})
        self.assertIn("left_only_change", e1_change.source)

        self.assertTrue(core.evidence)
        self.assertIn("D9", core.evidence[0]["violations"][0]["message"])

        # The original snapshot is preserved verbatim and is the retained version.
        self.assertEqual(baseline, baseline_before)
        retained = report.retained_snapshot()
        self.assertEqual(retained.tables["emp"]["e1"]["dcode"], "D1")
        self.assertEqual(retained.tables["dept"]["d1"]["dcode"], "D1")
        # Retained snapshot is an independent copy: mutating it must not touch report.
        retained.tables["emp"]["e1"]["dcode"] = "MUTATED"
        self.assertEqual(report.retained_snapshot().tables["emp"]["e1"]["dcode"], "D1")

        # Publishing a sample is refused on an infeasible report.
        with self.assertRaises(ValueError):
            report.choose_sample(0)

    def test_two_independent_defects_are_both_diagnosed(self) -> None:
        schema, baseline, left, right = two_defect_fixture()
        report = merge_branches(schema, baseline, left, right)

        self.assertFalse(report.feasible)
        core = report.unsat_core
        self.assertIsNotNone(core)
        assert core is not None

        diag_ids = {c.constraint_id for c in core.constraint_items}
        self.assertIn("fk:emp(dcode)->dept(dcode)", diag_ids)
        self.assertIn("unique:emp(eno)", diag_ids)

        # The deletion-based minimal core is a single inclusion-minimal witness
        # here (either defect alone already blocks the sole combination), and it
        # must be one of the two diagnosed constraints.
        minimal_ids = {c.constraint_id for c in core.minimal_constraint_core}
        self.assertTrue(minimal_ids <= {
            "fk:emp(dcode)->dept(dcode)", "unique:emp(eno)"})
        self.assertEqual(len(minimal_ids), 1)

        change_ids = {c.change_id for c in core.change_items}
        self.assertIn("change:emp:e1", change_ids)  # dangling dcode D9
        self.assertIn("change:emp:e2", change_ids)  # duplicate eno E1

        descriptions = " ".join(c.description for c in core.change_items)
        self.assertIn("D9", descriptions)

    def test_conflicts_present_but_no_combo_works_core_points_at_fixed_notnull(self) -> None:
        schema, baseline, left, right = badge_unsat_fixture()
        report = merge_branches(schema, baseline, left, right)

        # The same two local conflicts as the canonical example still exist...
        self.assertEqual(len(report.conflicts), 2)
        self.assertEqual(report.leaves_examined, 4)
        # ...but the fixed NULL badge makes every combination infeasible.
        self.assertFalse(report.feasible)
        for analysis in report.conflict_analyses:
            self.assertEqual(analysis.viable_option_ids, ())
            self.assertEqual(analysis.viable_values, ())

        core = report.unsat_core
        self.assertIsNotNone(core)
        assert core is not None
        minimal_ids = [c.constraint_id for c in core.minimal_constraint_core]
        self.assertEqual(minimal_ids, ["not_null:employee.badge"])

        diag_ids = {c.constraint_id for c in core.constraint_items}
        self.assertIn("not_null:employee.badge", diag_ids)
        # The canonical coupling violations remain observable in the diagnostics.
        self.assertIn("unique:department(dcode)", diag_ids)
        self.assertIn("unique:employee(dcode,tag)", diag_ids)
        self.assertIn("fk:employee(dcode)->department(dcode)", diag_ids)

        badge_change = next(
            c for c in core.change_items if c.change_id == "change:employee:E2")
        self.assertEqual(badge_change.column, "badge")
        self.assertIsNone(badge_change.merged_value["badge"])
        self.assertEqual(badge_change.baseline_value, {"badge": "B-E2"})

        # Baseline (valid, badge B-E2 on every row) is retained.
        retained = report.retained_snapshot()
        self.assertEqual(retained.tables["employee"]["E2"]["badge"], "B-E2")
        self.assertEqual(retained.tables["employee"]["E1"]["dcode"], "D0")

    def test_report_to_dict_is_json_serializable_and_keeps_baseline(self) -> None:
        import json

        schema, baseline, left, right = fk_break_fixture()
        report = merge_branches(schema, baseline, left, right)
        payload = report.to_dict()
        encoded = json.dumps(payload, ensure_ascii=False)
        self.assertIn("fk:emp(dcode)->dept(dcode)", encoded)
        self.assertIn("D9", encoded)
        self.assertFalse(payload["feasible"])
        # Serialized retained baseline carries the original business key.
        emp_records = payload["retained_baseline"]["emp"]
        self.assertEqual(emp_records[0]["dcode"], "D1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
