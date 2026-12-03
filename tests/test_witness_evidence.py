"""Table-driven evidence tests and extra three-valued-logic scenarios.

Every incomplete combination produced by the planner must carry a witness
that passes the independent :func:`evaluate_evidence` check (domains +
CHECK legality + query TRUE + every selected index absent).
"""

import unittest

from access_path_planner import (
    Column,
    IndexSpec,
    Parameter,
    Planner,
    PlannerConfig,
    evaluate_evidence,
)
from access_path_planner.demo import canonical_config


def not_equality_config(nullable=True):
    return PlannerConfig(
        columns=[Column("id", 1, 100, nullable=False),
                 Column("x", 0, 5, nullable=nullable)],
        query="NOT (x = :p)",
        parameters=[Parameter("p", 0, 5)],
        indexes=[IndexSpec("idx_nonnull", "x IS NOT NULL", 1.0)],
        table_scan_cost=10.0,
    )


def plain_equality_nullable_config():
    return PlannerConfig(
        columns=[Column("id", 1, 100, nullable=False),
                 Column("x", 0, 5, nullable=True)],
        query="x = :p",
        parameters=[Parameter("p", 0, 5)],
        indexes=[IndexSpec("idx_nonnull", "x IS NOT NULL", 1.0)],
        table_scan_cost=10.0,
    )


def multi_check_config():
    return PlannerConfig(
        columns=[
            Column("id", 1, 100, nullable=False),
            Column("x", -5, 10, nullable=True),
            Column("y", 1, 20, nullable=False),
        ],
        checks=["x >= 0", "y >= 5"],
        query="x IS NULL OR x = :p",
        parameters=[Parameter("p", 0, 10)],
        indexes=[
            IndexSpec("idx_x_nonneg", "x >= 0", 1.0),
            IndexSpec("idx_x_null", "x IS NULL", 1.0),
        ],
        table_scan_cost=10.0,
    )


class TestThreeValuedCoverageNuances(unittest.TestCase):
    def test_not_equality_null_rows_never_match_query(self):
        cfg = not_equality_config(nullable=True)
        result = Planner(cfg).plan()
        # The IS NOT NULL index contains every non-null row; NULL rows make
        # NOT (x = :p) evaluate to UNKNOWN and are filtered by WHERE.
        self.assertTrue(result.report_for(("idx_nonnull",)).complete)

        from access_path_planner import ConcreteTable
        rows = [{"id": 1, "x": None}] + [
            {"id": i + 2, "x": i} for i in range(6)  # x=0..5 -> ids 2..7
        ]
        table = ConcreteTable(cfg, rows)
        report = table.verify(result.best,
                              bindings=[{"p": p} for p in range(6)])
        self.assertTrue(report.ok, msg=report.summary())
        # p=0: x=0 row is excluded by NOT equality; x=1..5 match -> ids 3..7.
        check0 = next(c for c in report.checks if c.binding == {"p": 0})
        self.assertEqual(check0.expected_pks, [3, 4, 5, 6, 7])
        self.assertEqual(check0.actual_pks, [3, 4, 5, 6, 7])

    def test_plain_equality_does_not_need_null_index(self):
        cfg = plain_equality_nullable_config()
        result = Planner(cfg).plan()
        self.assertTrue(result.report_for(("idx_nonnull",)).complete)
        from access_path_planner import ConcreteTable
        rows = [{"id": 1, "x": None}] + [
            {"id": i + 2, "x": i} for i in range(6)
        ]
        table = ConcreteTable(cfg, rows)
        report = table.verify(result.best,
                              bindings=[{"p": p} for p in range(6)])
        self.assertTrue(report.ok, msg=report.summary())
        check3 = next(c for c in report.checks if c.binding == {"p": 3})
        self.assertEqual(check3.expected_pks, [5])  # x=3 -> id 5
        self.assertEqual(check3.actual_pks, [5])

    def test_multiple_checks_all_must_pass_but_unknown_is_legal(self):
        cfg = multi_check_config()
        result = Planner(cfg).plan()
        # Lone non-neg index: NULL x is legal via CHECK 1 (UNKNOWN) but the
        # witness search must still choose a y satisfying CHECK 2 (y >= 5).
        w = result.witness_for(("idx_x_nonneg",))
        self.assertIsNotNone(w)
        self.assertIsNone(w.row["x"])
        self.assertGreaterEqual(w.row["y"], 5)
        self.assertTrue(evaluate_evidence(
            cfg, ("idx_x_nonneg",), w.row, w.parameters))
        # A row that fails the second CHECK is not evidence even though x NULL.
        self.assertFalse(evaluate_evidence(
            cfg, ("idx_x_nonneg",),
            {"id": 1, "x": None, "y": 1}, {"p": 0},
        ))
        # The two-index merge (non-neg + null) is complete.
        self.assertTrue(result.report_for(
            ("idx_x_nonneg", "idx_x_null")).complete)


class TestAllWitnessesIndependentlyValid(unittest.TestCase):
    def test_canonical_witnesses(self):
        cfg = canonical_config()
        result = Planner(cfg).plan()
        for report in result.reports:
            if report.complete:
                self.assertIsNone(report.witness)
                continue
            self.assertIsNotNone(report.witness, msg=report.label)
            w = report.witness
            self.assertTrue(
                evaluate_evidence(cfg, report.index_names, w.row, w.parameters),
                msg=f"witness for {report.label} failed independent check: "
                    + w.summary(),
            )

    def test_interleaved_witnesses(self):
        cfg = PlannerConfig(
            columns=[Column("id", 1, 1000, nullable=False),
                     Column("x", 0, 30, nullable=False)],
            query="x = :p",
            parameters=[Parameter("p", 0, 30)],
            indexes=[
                IndexSpec("idx_r1", "x >= 0 AND x <= 10", 2.0),
                IndexSpec("idx_r2", "x >= 10 AND x <= 20", 2.0),
                IndexSpec("idx_r3", "x >= 22 AND x <= 30", 2.0),
                IndexSpec("idx_gap21", "x = 21", 1.0),
            ],
        )
        result = Planner(cfg).plan()
        for report in result.reports:
            if not report.complete:
                w = report.witness
                self.assertIsNotNone(w)
                self.assertTrue(evaluate_evidence(
                    cfg, report.index_names, w.row, w.parameters))

    def test_binding_values_always_in_declared_ranges(self):
        cfg = canonical_config()
        result = Planner(cfg).plan()
        for report in result.reports:
            if report.witness is None:
                continue
            for name, value in report.witness.parameters.items():
                parameter = cfg.parameter(name)
                self.assertTrue(parameter.lo <= value <= parameter.hi)
            for column in cfg.columns:
                value = report.witness.row[column.name]
                if value is None:
                    self.assertTrue(column.nullable)
                else:
                    self.assertTrue(column.lo <= value <= column.hi)


if __name__ == "__main__":
    unittest.main()
