"""The task's mandatory interleaving check.

Two local conflicts each have exactly two options (A/B).  Naive local merging
would accept all four pairings.  The whole-database constraint check
(composite unique key ``employee(dcode, tag)``, implicit unique business key
``department(dcode)`` and the business-key FK
``employee.dcode -> department.dcode`` plus NOT NULL) admits exactly one
combination: (B, B), i.e. both right-branch values.
"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from mergekit import (  # noqa: E402
    build_candidate,
    check_database,
    merge_branches,
    render_report,
)
from canonical_fixture import (  # noqa: E402
    CANONICAL_BOTH_LEFT,
    CANONICAL_BOTH_RIGHT,
    CANONICAL_LEFT_RIGHT,
    CANONICAL_RIGHT_LEFT,
    C_DEPT_CODE,
    C_EMP_DCODE,
    canonical_schema,
    canonical_snapshots,
)


class CanonicalCouplingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = canonical_schema()
        cls.base, cls.left, cls.right = canonical_snapshots()
        cls.report = merge_branches(cls.schema, cls.base, cls.left, cls.right)
        cls.plan = cls.report.plan

    def test_exactly_two_conflicts_each_with_two_options(self) -> None:
        self.assertEqual(len(self.report.conflicts), 2)
        by_id = {c.id: c for c in self.report.conflicts}
        self.assertEqual(set(by_id), {C_DEPT_CODE, C_EMP_DCODE})
        for conflict in self.report.conflicts:
            self.assertEqual(len(conflict.options), 2)
            self.assertEqual(conflict.option_ids, ("left", "right"))
        self.assertEqual(
            [o.value for o in by_id[C_DEPT_CODE].options], ["A", "B"])
        self.assertEqual(
            [o.value for o in by_id[C_EMP_DCODE].options], ["A", "B"])

    def test_search_space_is_exactly_four_combinations(self) -> None:
        self.assertEqual(self.report.leaves_examined, 4)

    def test_exactly_one_of_four_combinations_is_feasible(self) -> None:
        self.assertTrue(self.report.feasible)
        self.assertEqual(self.report.feasible_count, 1)
        chosen = self.report.combinations[0]
        self.assertEqual(chosen.assignment, CANONICAL_BOTH_RIGHT)
        # The chosen candidate is genuinely constraint-clean.
        self.assertEqual(check_database(self.schema, chosen.database), [])

    def test_only_b_value_extends_each_conflict_to_a_feasible_database(self) -> None:
        viable = self.report.viable_values()
        self.assertEqual(viable[C_DEPT_CODE], ["B"])
        self.assertEqual(viable[C_EMP_DCODE], ["B"])
        analyses = {a.conflict.id: a for a in self.report.conflict_analyses}
        self.assertEqual(analyses[C_DEPT_CODE].viable_option_ids, ("right",))
        self.assertEqual(analyses[C_EMP_DCODE].viable_option_ids, ("right",))

    def test_sample_tables_show_the_unique_valid_version(self) -> None:
        db = self.report.choose_sample()
        dept = db.tables["department"]
        emp = db.tables["employee"]
        self.assertEqual(dept["D1"]["dcode"], "B")
        self.assertEqual(dept["D2"]["dcode"], "A")
        self.assertEqual(emp["E1"]["dcode"], "B")
        self.assertEqual(emp["E1"]["tag"], "T")
        self.assertEqual(emp["E2"]["dcode"], "A")
        self.assertEqual(emp["E2"]["tag"], "T")
        # The sample is one atomic multi-table version containing both tables.
        self.assertEqual(set(db.tables), {"department", "employee"})
        self.assertEqual(len(self.report.samples), 1)

    def test_all_four_combinations_audited_with_expected_failures(self) -> None:
        cases = [
            (CANONICAL_BOTH_LEFT, {
                "unique:department(dcode)",
                "unique:employee(dcode,tag)",
            }),
            (CANONICAL_LEFT_RIGHT, {
                "unique:department(dcode)",
                "fk:employee(dcode)->department(dcode)",
            }),
            (CANONICAL_RIGHT_LEFT, {
                "unique:employee(dcode,tag)",
            }),
            (CANONICAL_BOTH_RIGHT, set()),
        ]
        for assignment, expected_bad_cids in cases:
            with self.subTest(assignment=assignment):
                candidate = build_candidate(self.plan, assignment)
                violations = check_database(self.schema, candidate)
                bad_cids = {v.constraint_id for v in violations}
                self.assertEqual(bad_cids, expected_bad_cids)

    def test_render_report_contains_key_conclusions(self) -> None:
        text = render_report(self.report)
        self.assertIn("是否存在满足全库约束的组合: 是", text)
        self.assertIn("可行取值 [B]", text)
        self.assertIn("样表 #1", text)
        self.assertIn("department", text)
        self.assertIn("employee", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
