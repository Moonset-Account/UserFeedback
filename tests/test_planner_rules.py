"""Tests for planner enumeration, cost choice, range-sensitive completeness
and input validation."""

import unittest

from access_path_planner import (
    Column,
    IndexSpec,
    Parameter,
    Planner,
    PlannerConfig,
    evaluate_evidence,
    plan_access_paths,
)


def simple_config(**overrides):
    defaults = dict(
        columns=[Column("id", 1, 100, nullable=False),
                 Column("x", 0, 10, nullable=False)],
        primary_key="id",
        query="x = :p",
        parameters=[Parameter("p", 0, 10)],
        indexes=[IndexSpec("idx_x", "x >= 0", 1.0)],
        table_scan_cost=100.0,
    )
    defaults.update(overrides)
    return PlannerConfig(**defaults)


class TestValidation(unittest.TestCase):
    def test_nine_indexes_rejected_eight_allowed(self):
        indexes = [
            IndexSpec(f"idx_{i}", "x >= 0", 1.0) for i in range(9)
        ]
        with self.assertRaises(ValueError):
            simple_config(indexes=indexes)

        eight = [IndexSpec(f"idx_{i}", "x >= 0", 1.0) for i in range(8)]
        cfg = simple_config(indexes=eight)
        result = Planner(cfg).plan()
        self.assertEqual(len(result.reports), (1 << 8) - 1)  # 255 subsets

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            simple_config(columns=[Column("id", 1, 10), Column("id", 1, 10)])
        with self.assertRaises(ValueError):
            simple_config(
                indexes=[IndexSpec("a", "x >= 0", 1),
                         IndexSpec("a", "x <= 10", 1)]
            )
        with self.assertRaises(ValueError):
            simple_config(parameters=[Parameter("p", 0, 1), Parameter("p", 0, 1)])

    def test_primary_key_must_exist_and_be_not_null(self):
        with self.assertRaises(ValueError):
            simple_config(primary_key="missing")
        with self.assertRaises(ValueError):
            simple_config(
                columns=[Column("id", 1, 10, nullable=True),
                         Column("x", 0, 10, nullable=False)],
                primary_key="id",
            )

    def test_unknown_column_in_query_rejected(self):
        with self.assertRaises(ValueError):
            simple_config(query="y = :p")

    def test_undeclared_parameter_rejected(self):
        with self.assertRaises(ValueError):
            simple_config(query="x = :q", parameters=[Parameter("p", 0, 10)])

    def test_parameter_in_index_predicate_rejected(self):
        with self.assertRaises(ValueError):
            simple_config(indexes=[IndexSpec("idx_bad", "x >= :p", 1.0)])

    def test_negative_cost_rejected(self):
        with self.assertRaises(ValueError):
            simple_config(indexes=[IndexSpec("idx_bad", "x >= 0", -1.0)])

    def test_unknown_index_lookup_raises(self):
        result = plan_access_paths(simple_config())
        with self.assertRaises(KeyError):
            result.witness_for("does_not_exist")


class TestRangeSensitiveCompleteness(unittest.TestCase):
    def test_combo_complete_for_narrow_range_incomplete_for_wide(self):
        narrow = simple_config(
            parameters=[Parameter("p", 0, 5)],
            indexes=[IndexSpec("idx_le5", "x <= 5", 1.0)],
            table_scan_cost=100.0,
        )
        narrow_result = Planner(narrow).plan()
        report = narrow_result.report_for(("idx_le5",))
        self.assertTrue(report.complete, msg=report.witness)
        self.assertEqual(narrow_result.best.kind, "index_merge")
        self.assertEqual(narrow_result.best.index_names, ("idx_le5",))

        wide = simple_config(
            parameters=[Parameter("p", 0, 10)],
            indexes=[IndexSpec("idx_le5", "x <= 5", 1.0)],
        )
        wide_result = Planner(wide).plan()
        wide_report = wide_result.report_for(("idx_le5",))
        self.assertFalse(wide_report.complete)
        # The hand-built boundary-style tuple is valid evidence.
        self.assertTrue(
            evaluate_evidence(
                wide, ("idx_le5",), {"id": 1, "x": 6}, {"p": 6}
            )
        )
        # Only one incomplete index combo exists -> full scan is selected.
        self.assertEqual(wide_result.best.kind, "full_scan")

    def test_singleton_parameter_range_is_one_binding(self):
        cfg = simple_config(
            parameters=[Parameter("p", 3, 3)],
            indexes=[IndexSpec("idx_x", "x >= 0", 1.0)],
        )
        result = Planner(cfg).plan()
        # x domain 0..10 non-null and idx_x predicate x>=0 covers every row,
        # so the equality query is fully covered at the single binding p=3.
        self.assertTrue(result.report_for(("idx_x",)).complete)


class TestCostOptimization(unittest.TestCase):
    def test_merge_cheaper_than_single_broad_index(self):
        # Partition [0,10] into low [0,5] and high [6,10].
        cfg = simple_config(
            query="x = :p",
            parameters=[Parameter("p", 0, 10)],
            indexes=[
                IndexSpec("idx_low", "x <= 5", 1.0),
                IndexSpec("idx_high", "x >= 6", 1.0),
                IndexSpec("idx_all", "x >= 0", 3.0),
            ],
            table_scan_cost=100.0,
        )
        result = Planner(cfg).plan()
        self.assertEqual(result.best.kind, "index_merge")
        self.assertEqual(result.best.index_names, ("idx_low", "idx_high"))
        self.assertAlmostEqual(result.best.cost, 2.0)
        # Each half alone is incomplete (the other region is the witness).
        self.assertFalse(result.report_for(("idx_low",)).complete)
        self.assertFalse(result.report_for(("idx_high",)).complete)
        # The broad single index is complete but pricier.
        self.assertTrue(result.report_for(("idx_all",)).complete)

    def test_full_scan_wins_when_indexes_are_expensive(self):
        cfg = simple_config(
            indexes=[IndexSpec("idx_x", "x >= 0", 500.0)],
            table_scan_cost=10.0,
        )
        result = Planner(cfg).plan()
        # idx_x is complete here (x is NOT NULL domain 0..10, predicate x>=0
        # is TRUE for every row), but its cost exceeds the full scan.
        self.assertTrue(result.report_for(("idx_x",)).complete)
        self.assertEqual(result.best.kind, "full_scan")
        self.assertAlmostEqual(result.best.cost, 10.0)

    def test_full_scan_wins_when_no_combo_is_complete(self):
        # Nullable x with the null-or-equality query but only a non-neg index.
        cfg = PlannerConfig(
            columns=[Column("id", 1, 100, nullable=False),
                     Column("x", -10, 100, nullable=True)],
            checks=["x >= 0"],
            query="x IS NULL OR x = :p",
            parameters=[Parameter("p", -5, 10)],
            indexes=[IndexSpec("idx_nonneg", "x >= 0", 1.0)],
            table_scan_cost=7.0,
        )
        result = Planner(cfg).plan()
        self.assertFalse(result.report_for(("idx_nonneg",)).complete)
        self.assertEqual(result.best.kind, "full_scan")
        self.assertAlmostEqual(result.best.cost, 7.0)

    def test_cost_tie_break_is_deterministic(self):
        cfg = simple_config(
            query="x >= 0",  # always true over the non-null domain
            parameters=[],
            indexes=[
                IndexSpec("idx_b", "x IS NOT NULL", 5.0),
                IndexSpec("idx_a", "x >= 0", 5.0),
            ],
            table_scan_cost=100.0,
        )
        result = Planner(cfg).plan()
        self.assertEqual(result.best.index_names, ("idx_a",))
        # Re-running yields the same plan.
        again = Planner(cfg).plan()
        self.assertEqual(again.best, result.best)


class TestInterleavedRegions(unittest.TestCase):
    """Three ranged indexes with an uncovered integer gap at x=21 plus a
    point index that fills the gap.  Only the four-index merge is complete."""

    @classmethod
    def setUpClass(cls):
        cls.cfg = PlannerConfig(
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
            table_scan_cost=100.0,
        )
        cls.result = Planner(cls.cfg).plan()

    def test_three_ranges_miss_gap_21(self):
        report = self.result.report_for(("idx_r1", "idx_r2", "idx_r3"))
        self.assertFalse(report.complete)
        w = report.witness
        self.assertIsNotNone(w)
        self.assertEqual((w.row["x"], w.parameters["p"]), (21, 21))
        self.assertTrue(
            evaluate_evidence(
                self.cfg,
                ("idx_r1", "idx_r2", "idx_r3"),
                {"id": 1, "x": 21},
                {"p": 21},
            )
        )

    def test_four_index_merge_is_cheapest_complete(self):
        best = self.result.best
        self.assertEqual(best.index_names,
                         ("idx_r1", "idx_r2", "idx_r3", "idx_gap21"))
        self.assertAlmostEqual(best.cost, 7.0)

    def test_removing_any_region_opens_a_gap(self):
        # Drop the gap filler -> 21 missing.
        self.assertFalse(
            self.result.report_for(("idx_r1", "idx_r2", "idx_r3")).complete
        )
        # Drop r3 -> values 22..30 missing (witness x=22 via evidence check).
        self.assertTrue(
            evaluate_evidence(
                self.cfg,
                ("idx_r1", "idx_r2", "idx_gap21"),
                {"id": 1, "x": 22},
                {"p": 22},
            )
        )
        # Drop r1 -> values 0..9 missing.
        self.assertTrue(
            evaluate_evidence(
                self.cfg,
                ("idx_r2", "idx_r3", "idx_gap21"),
                {"id": 1, "x": 3},
                {"p": 3},
            )
        )


if __name__ == "__main__":
    unittest.main()
