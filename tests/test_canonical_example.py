"""The exact scenario from the task statement.

CHECK (x >= 0) keeps NULL-x rows legal (UNKNOWN); the query
``x IS NULL OR x = :p`` needs both the NULL rows and the equality matches.
A lone ``x >= 0`` partial index misses the NULL rows; an ``x > 0`` index
plus an ``x IS NULL`` index still misses the boundary row ``x = 0``.
The planner must choose ``{idx_x_nonneg, idx_x_null}`` and that plan must
match a full-table query on the concrete table for every binding.
"""

import unittest

from access_path_planner import (
    ConcreteTable,
    Plan,
    Planner,
    evaluate_evidence,
    iter_bindings,
)
from access_path_planner.demo import canonical_config, canonical_table, run_demo


class TestCanonicalExample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = canonical_config()
        cls.result = Planner(cls.config).plan()
        cls.table = canonical_table(cls.config)

    def test_selected_plan_is_textbook_combo_and_cheapest_complete(self):
        best = self.result.best
        self.assertEqual(best.kind, "index_merge")
        self.assertEqual(best.index_names, ("idx_x_nonneg", "idx_x_null"))
        self.assertAlmostEqual(best.cost, 13.0)
        # The cheaper boundary-gapped combo is incomplete and must not win.
        gap = self.result.report_for(("idx_x_positive", "idx_x_null"))
        self.assertFalse(gap.complete)
        self.assertAlmostEqual(gap.cost, 8.0)
        self.assertLess(best.cost, self.result.full_scan.cost)

    def test_all_256_style_subsets_count(self):
        # 3 indexes -> 7 non-empty subsets plus the full-scan candidate.
        self.assertEqual(len(self.result.reports), 7)
        self.assertEqual(len(self.result.index_reports), 7)

    def test_lone_nonneg_index_witness_is_null_row(self):
        report = self.result.report_for(("idx_x_nonneg",))
        self.assertFalse(report.complete)
        w = report.witness
        self.assertIsNotNone(w)
        # Deterministic boundary/NULL-first ordering yields the textbook case.
        self.assertEqual(w.row, {"id": 1, "x": None})
        self.assertEqual(w.parameters, {"p": 0})
        # The evidence must independently validate.
        self.assertTrue(
            evaluate_evidence(
                self.config, ("idx_x_nonneg",), w.row, w.parameters
            )
        )
        # A different pk / binding is equally valid evidence.
        self.assertTrue(
            evaluate_evidence(
                self.config,
                ("idx_x_nonneg",),
                {"id": 99, "x": None},
                {"p": -5},
            )
        )

    def test_positive_plus_null_index_has_zero_boundary_gap(self):
        w = self.result.witness_for(("idx_x_positive", "idx_x_null"))
        self.assertIsNotNone(w)
        self.assertEqual(w.row["x"], 0)
        self.assertEqual(w.parameters, {"p": 0})
        self.assertTrue(
            evaluate_evidence(
                self.config,
                ("idx_x_positive", "idx_x_null"),
                {"id": 7, "x": 0},
                {"p": 0},
            )
        )

    def test_legal_negative_row_is_not_evidence_under_check(self):
        # x=-1 makes CHECK (x >= 0) FALSE -> the row is illegal and cannot
        # serve as evidence even if the query would match at :p = -1.
        self.assertFalse(
            evaluate_evidence(
                self.config,
                ("idx_x_nonneg",),
                {"id": 1, "x": -1},
                {"p": -1},
            )
        )

    def test_textbook_combo_is_complete_for_every_binding(self):
        for names in [
            ("idx_x_nonneg", "idx_x_null"),
            ("idx_x_nonneg", "idx_x_null", "idx_x_positive"),
        ]:
            report = self.result.report_for(names)
            self.assertTrue(report.complete, msg=names)
            self.assertIsNone(report.witness)

    def test_best_plan_matches_full_scan_for_all_16_bindings(self):
        bindings = list(iter_bindings(self.config))
        self.assertEqual(len(bindings), 16)  # p in [-5, 10]
        report = self.table.verify(self.result.best, bindings=bindings)
        self.assertTrue(report.ok, msg=report.summary())
        self.assertEqual(len(report.checks), 16)

    def test_specific_bindings_row_sets(self):
        def plan_pks(p):
            return self.table.execute(self.result.best, {"p": p}).matched_pks

        self.assertEqual(plan_pks(-5), [1])   # only NULL row
        self.assertEqual(plan_pks(-1), [1])
        self.assertEqual(plan_pks(0), [1, 2])  # NULL row + x=0 boundary
        self.assertEqual(plan_pks(1), [1, 3])
        self.assertEqual(plan_pks(7), [1, 4])
        # The table has no row with x == 10 (id=6 carries x=100, the domain
        # high end), so at p=10 only the NULL row id=1 matches.
        self.assertEqual(plan_pks(10), [1])

    def test_rejected_gap_combo_actually_drops_concrete_row(self):
        gap_plan = Plan(
            kind="index_merge",
            index_names=("idx_x_positive", "idx_x_null"),
            cost=8.0,
        )
        execution = self.table.execute(gap_plan, {"p": 0})
        expected = self.table.full_scan_pks({"p": 0})
        self.assertEqual(expected, [1, 2])
        self.assertEqual(execution.matched_pks, [1])
        self.assertIn(2, [pk for pk in expected if pk not in set(execution.matched_pks)])

        report = self.table.verify(gap_plan, bindings=[{"p": 0}])
        self.assertFalse(report.ok)
        self.assertEqual(report.failures()[0].missing_pks, [2])

    def test_demo_entry_outcome(self):
        outcome = run_demo(verbose=False)
        self.assertTrue(outcome.best_verification.ok)
        self.assertEqual(outcome.result.best.index_names,
                         ("idx_x_nonneg", "idx_x_null"))
        self.assertEqual(outcome.gap_mismatch["missing_pks"], [2])
        self.assertIsNotNone(outcome.null_combo_witness)
        self.assertIsNotNone(outcome.gap_combo_witness)


if __name__ == "__main__":
    unittest.main()
