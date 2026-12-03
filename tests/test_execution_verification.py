"""Tests for concrete-table execution, PK dedup, 回表 recheck and the
row-by-row verification harness (including seeded synthetic tables)."""

import unittest

from access_path_planner import (
    Column,
    ConcreteTable,
    IllegalRowError,
    IndexSpec,
    Parameter,
    Plan,
    Planner,
    PlannerConfig,
    all_bindings,
    boundary_table,
)
from access_path_planner.demo import canonical_config
from access_path_planner.execution import random_legal_table


def overlap_config():
    return PlannerConfig(
        columns=[Column("id", 1, 100, nullable=False),
                 Column("x", 0, 10, nullable=False)],
        query="x >= 0",
        parameters=[],
        indexes=[
            IndexSpec("idx_lo", "x >= 0", 1.0),
            IndexSpec("idx_hi", "x <= 10", 1.0),
        ],
        table_scan_cost=10.0,
    )


def equality_config():
    return PlannerConfig(
        columns=[Column("id", 1, 100, nullable=False),
                 Column("x", 0, 5, nullable=False)],
        query="x = :p",
        parameters=[Parameter("p", 0, 5)],
        indexes=[IndexSpec("idx_broad", "x >= 0", 1.0)],
        table_scan_cost=10.0,
    )


def rich_config(seed_topic="rich"):
    return PlannerConfig(
        columns=[
            Column("id", 1, 500, nullable=False),
            Column("x", -20, 20, nullable=True),
            Column("y", 0, 10, nullable=False),
        ],
        checks=["x >= 0"],
        query="(x IS NULL OR x = :px) AND y = :py",
        parameters=[Parameter("px", -5, 15), Parameter("py", 0, 10)],
        indexes=[
            IndexSpec("idx_x_nonneg", "x >= 0", 4.0),
            IndexSpec("idx_x_null", "x IS NULL", 2.0),
            IndexSpec("idx_y", "y >= 0", 3.0),
            IndexSpec("idx_y_eq5", "y = 5", 1.0),
        ],
        table_scan_cost=50.0,
    )


class TestExecutionSemantics(unittest.TestCase):
    def test_union_deduplicates_by_primary_key(self):
        cfg = overlap_config()
        rows = [{"id": i + 1, "x": i} for i in range(11)]  # x = 0..10
        table = ConcreteTable(cfg, rows)
        plan = Plan("index_merge", ("idx_lo", "idx_hi"), 2.0)
        execution = table.execute(plan, {})

        # Every row is in BOTH indexes; the union must dedupe to 11 PKs.
        self.assertEqual(execution.index_pk_sets["idx_lo"], set(range(1, 12)))
        self.assertEqual(execution.index_pk_sets["idx_hi"], set(range(1, 12)))
        self.assertEqual(execution.union_pks, list(range(1, 12)))
        self.assertEqual(execution.matched_pks, list(range(1, 12)))
        self.assertEqual(len(execution.matched_pks), len(set(execution.matched_pks)))

        report = table.verify(plan, bindings=[{}])
        self.assertTrue(report.ok)

    def test_table_recheck_filters_rows_not_matching_query(self):
        cfg = equality_config()
        rows = [{"id": i + 1, "x": i} for i in range(6)]  # x = 0..5
        table = ConcreteTable(cfg, rows)
        plan = Plan("index_merge", ("idx_broad",), 1.0)

        execution = table.execute(plan, {"p": 3})
        # The broad index returns all six rows; 回表 recheck keeps x == 3
        # which is primary key 4 (id = x + 1).
        self.assertEqual(execution.union_pks, [1, 2, 3, 4, 5, 6])
        self.assertEqual(execution.matched_pks, [4])
        self.assertEqual(execution.recheck_dropped_pks, [1, 2, 3, 5, 6])

        report = table.verify(plan, bindings=[{"p": p} for p in range(6)])
        self.assertTrue(report.ok, msg=report.summary())
        self.assertEqual([c.expected_pks for c in report.checks],
                         [[1], [2], [3], [4], [5], [6]])

    def test_full_scan_plan_is_naive_evaluation(self):
        cfg = equality_config()
        rows = [{"id": i + 1, "x": i} for i in range(6)]
        table = ConcreteTable(cfg, rows)
        plan = Plan("full_scan", (), cfg.table_scan_cost)
        execution = table.execute(plan, {"p": 2})
        self.assertEqual(execution.matched_pks, [3])
        self.assertEqual(table.full_scan_pks({"p": 2}), [3])


class TestTableValidationAndSyntheticData(unittest.TestCase):
    def test_check_violating_row_rejected_by_default(self):
        cfg = canonical_config()
        good = [{"id": 1, "x": None}, {"id": 2, "x": 0}]
        table = ConcreteTable(cfg, good)
        self.assertEqual(len(table), 2)
        with self.assertRaises(IllegalRowError):
            ConcreteTable(cfg, good + [{"id": 3, "x": -1}])
        raw = ConcreteTable(cfg, good + [{"id": 3, "x": -1}],
                           validate_checks=False)
        self.assertEqual(len(raw), 3)

    def test_domain_and_pk_validation(self):
        cfg = equality_config()
        with self.assertRaises(ValueError):
            ConcreteTable(cfg, [{"id": 1, "x": 99}])  # x outside [0,5]
        with self.assertRaises(ValueError):
            ConcreteTable(cfg, [{"id": 1, "x": None}])  # x NOT NULL
        with self.assertRaises(ValueError):
            ConcreteTable(cfg, [{"id": 1, "x": 0}, {"id": 1, "x": 1}])  # dup pk
        with self.assertRaises(ValueError):
            ConcreteTable(cfg, [{"x": 0}])  # missing pk column

    def test_boundary_table_covers_null_zero_endpoint_and_is_legal(self):
        table = boundary_table(canonical_config())
        self.assertEqual([row["x"] for row in table.rows], [None, 0, 100])
        self.assertEqual([row["id"] for row in table.rows], [1, 2, 3])
        # The selected canonical plan verifies on this boundary table too.
        result = Planner(canonical_config()).plan()
        report = table.verify(result.best)  # all 16 bindings (small product)
        self.assertTrue(report.ok, msg=report.summary())

    def test_seeded_random_table_is_deterministic_and_legal(self):
        cfg = rich_config()
        table_a = random_legal_table(cfg, n_rows=50, seed=42)
        table_b = random_legal_table(cfg, n_rows=50, seed=42)
        self.assertEqual([r["id"] for r in table_a.rows],
                         [r["id"] for r in table_b.rows])
        self.assertEqual([r for r in table_a.rows], [r for r in table_b.rows])
        # All rows pass the CHECK by construction.
        self.assertTrue(all(table_a.is_legal_row(r) for r in table_a.rows))
        # The random table actually contains NULL-x rows (seeded probability).
        self.assertTrue(any(r["x"] is None for r in table_a.rows))

    def test_property_all_complete_combos_match_full_scan_on_random_table(self):
        cfg = rich_config()
        result = Planner(cfg).plan()
        table = random_legal_table(cfg, n_rows=60, seed=20261204)
        bindings = all_bindings(cfg)  # 21 * 11 = 231 bindings
        self.assertEqual(len(bindings), 231)

        checked = 0
        for report in result.reports:
            if not report.complete:
                continue
            plan = Plan(
                kind="index_merge",
                index_names=report.index_names,
                cost=report.cost,
            )
            verification = table.verify(plan, bindings=bindings)
            self.assertTrue(
                verification.ok,
                msg=f"complete combo {report.index_names} diverged: "
                    + verification.summary(),
            )
            checked += 1
        self.assertGreaterEqual(checked, 1)

        # The planner's chosen best is itself verified across every binding.
        best_report = table.verify(result.best, bindings=bindings)
        self.assertTrue(best_report.ok, msg=best_report.summary())

    def test_verify_detects_a_gapped_combo_on_interleaved_table(self):
        cfg = PlannerConfig(
            columns=[Column("id", 1, 100, nullable=False),
                     Column("x", 0, 30, nullable=False)],
            query="x = :p",
            parameters=[Parameter("p", 0, 30)],
            indexes=[
                IndexSpec("idx_r1", "x >= 0 AND x <= 10", 2.0),
                IndexSpec("idx_r2", "x >= 10 AND x <= 20", 2.0),
                IndexSpec("idx_r3", "x >= 22 AND x <= 30", 2.0),
            ],
            table_scan_cost=100.0,
        )
        rows = [{"id": i + 1, "x": i} for i in range(31)]  # x = 0..30
        table = ConcreteTable(cfg, rows)
        gap_plan = Plan("index_merge",
                        ("idx_r1", "idx_r2", "idx_r3"), 6.0)
        report = table.verify(gap_plan, bindings=[{"p": 21}])
        self.assertFalse(report.ok)
        self.assertEqual(report.failures()[0].missing_pks, [22])  # x=21 -> id 22

        # With only the three ranges (no gap-filler index) every index combo
        # is incomplete, so the planner falls back to the full table scan.
        result = Planner(cfg).plan()
        self.assertEqual(result.best.kind, "full_scan")
        full_report = table.verify(result.best, bindings=[{"p": 21}])
        self.assertTrue(full_report.ok)


if __name__ == "__main__":
    unittest.main()
