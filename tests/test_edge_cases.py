"""Edge cases: infeasibility explanations, validation and empty inputs."""

import unittest

from amount_migration import (
    LEDGER_KEY,
    BudgetExceeded,
    ConflictConstraint,
    DetailRow,
    GroupTotal,
    LevelConfig,
    MidpointRule,
    migrate,
)
from amount_migration.solver import Solver


def unit_configs(rule=MidpointRule.HALF_UP):
    return {
        "category": LevelConfig(1, rule),
        "month": LevelConfig(1, rule),
        "ledger": LevelConfig(1, rule),
    }


class InfeasibilityTests(unittest.TestCase):
    def test_single_row_contradiction_explained(self):
        rows = [DetailRow(1, 5, 0, 5, "A", "m1")]
        totals = [
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 10),
            GroupTotal("ledger", LEDGER_KEY, 10),
        ]
        result = migrate(rows, unit_configs(), totals)
        self.assertFalse(result.feasible)
        self.assertEqual(result.details, ())
        self.assertTrue(result.conflicts)
        kinds = {(c.kind, c.row_id, c.level) for c in result.conflicts}
        # The row cap (high=5) is indispensable and must appear.
        self.assertIn(("candidate_range", 1, None), kinds)
        # At least one of the recorded totals of 10 is indispensable too.
        self.assertTrue(
            any(c.kind == "group_total" and c.recorded == 10 for c in result.conflicts)
        )
        self._assert_mus_minimal(rows, unit_configs(), totals, result.conflicts)

    def test_two_group_totals_cannot_both_hold(self):
        # One shared row: month demands value 20 while category and ledger
        # demand 10.  Category and ledger are the same constraint on a single
        # row, so one of them is redundant; the MUS contains the month total
        # and one of the two value-10 totals.
        rows = [DetailRow(1, 10, 0, 30, "A", "m1")]
        totals = [
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 20),
            GroupTotal("ledger", LEDGER_KEY, 10),
        ]
        result = migrate(rows, unit_configs(), totals)
        self.assertFalse(result.feasible)
        group_conflicts = [c for c in result.conflicts if c.kind == "group_total"]
        levels = {c.level for c in group_conflicts}
        self.assertIn("month", levels)
        self.assertTrue({"category", "ledger"} & levels)
        # The two contradictory recorded values are both represented.
        recorded = {c.recorded for c in group_conflicts}
        self.assertEqual(recorded, {10, 20})
        self._assert_mus_minimal(rows, unit_configs(), totals, result.conflicts)

    def test_half_even_excluded_endpoint_is_infeasible(self):
        rows = [DetailRow(1, 5, 5, 5, "A", "m1")]
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_EVEN),
            "month": LevelConfig(1, MidpointRule.HALF_EVEN),
            "ledger": LevelConfig(1, MidpointRule.HALF_EVEN),
        }
        totals = [
            # Raw sum 5 is the left tie of recorded 10 (odd quotient); both
            # neighbouring multiples are even, so 5 rounds to 0 and is an
            # excluded endpoint of 10's feasible cell.
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 5),
            GroupTotal("ledger", LEDGER_KEY, 5),
        ]
        result = migrate(rows, configs, totals)
        self.assertFalse(result.feasible)
        self.assertTrue(
            any(c.level == "category" for c in result.conflicts)
        )
        self._assert_mus_minimal(rows, configs, totals, result.conflicts)

    def _assert_mus_minimal(self, rows, configs, totals, conflicts):
        """Validate an irreducible infeasible subset.

        The reported set must be infeasible as a whole, yet removing any
        single reported member while keeping the other reported members
        makes the system feasible.  Constraints absent from the MUS are
        redundant for this contradiction and are deliberately suspended here.
        """
        self.assertIsInstance(conflicts, tuple)
        self.assertTrue(all(isinstance(c, ConflictConstraint) for c in conflicts))
        reported = set()
        for c in conflicts:
            if c.kind == "candidate_range":
                reported.add(("range", c.row_id))
            else:
                reported.add(("total", (c.level, c.key)))
        self.assertEqual(len(reported), len(conflicts))

        universe = set()
        for row in rows:
            universe.add(("range", row.row_id))
        for t in totals:
            universe.add(("total", (t.level, t.key)))
        self.assertTrue(reported <= universe)

        def feasible_with(reported_set, removed):
            disabled = {payload for kind, payload in removed if kind == "range"}
            kept_totals = [
                t
                for t in totals
                if ("total", (t.level, t.key)) in reported_set
                and ("total", (t.level, t.key)) not in removed
            ]
            return Solver(rows, configs, kept_totals, disabled).feasible()

        # The reported subset on its own is infeasible (no constraint removed).
        self.assertFalse(feasible_with(reported, set()))
        # Dropping any single reported member restores feasibility.
        for victim in reported:
            self.assertTrue(
                feasible_with(reported, {victim}),
                f"conflict set not minimal: dropping only {victim} from the "
                f"reported subset still leaves it infeasible",
            )


class ValidationTests(unittest.TestCase):
    def _rows(self):
        return [DetailRow(1, 5, 0, 10, "A", "m1")]

    def _totals(self):
        return [
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 10),
            GroupTotal("ledger", LEDGER_KEY, 10),
        ]

    def test_missing_level_rejected(self):
        with self.assertRaises(ValueError):
            migrate(
                self._rows(),
                {"category": LevelConfig(1, MidpointRule.HALF_UP)},
                self._totals(),
            )

    def test_bad_scale_rejected(self):
        configs = {
            "category": LevelConfig(0, MidpointRule.HALF_UP),
            "month": LevelConfig(1, MidpointRule.HALF_UP),
            "ledger": LevelConfig(1, MidpointRule.HALF_UP),
        }
        with self.assertRaises(ValueError):
            migrate(self._rows(), configs, self._totals())

    def test_reference_outside_range_rejected(self):
        with self.assertRaises(ValueError):
            migrate(
                [DetailRow(1, 99, 0, 10, "A", "m1")],
                unit_configs(),
                self._totals(),
            )

    def test_empty_candidate_range_rejected(self):
        with self.assertRaises(ValueError):
            migrate(
                [DetailRow(1, 5, 8, 4, "A", "m1")],
                unit_configs(),
                self._totals(),
            )

    def test_duplicate_row_id_rejected(self):
        rows = [
            DetailRow(1, 5, 0, 10, "A", "m1"),
            DetailRow(1, 6, 0, 10, "B", "m2"),
        ]
        with self.assertRaises(ValueError):
            migrate(rows, unit_configs(), [])

    def test_recorded_not_multiple_of_scale_rejected(self):
        totals = [
            GroupTotal("category", "A", 7),  # scale 10
            GroupTotal("month", "m1", 5),
            GroupTotal("ledger", LEDGER_KEY, 5),
        ]
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_UP),
            "month": LevelConfig(5, MidpointRule.HALF_UP),
            "ledger": LevelConfig(5, MidpointRule.HALF_UP),
        }
        with self.assertRaises(ValueError):
            migrate(self._rows(), configs, totals)

    def test_unknown_group_key_rejected(self):
        totals = [
            GroupTotal("category", "Z", 10),
            GroupTotal("month", "m1", 10),
            GroupTotal("ledger", LEDGER_KEY, 10),
        ]
        with self.assertRaises(ValueError):
            migrate(self._rows(), unit_configs(), totals)

    def test_duplicate_total_rejected(self):
        totals = [
            GroupTotal("category", "A", 10),
            GroupTotal("category", "A", 20),
        ]
        with self.assertRaises(ValueError):
            migrate(self._rows(), unit_configs(), totals)


class EmptyAndBudgetTests(unittest.TestCase):
    def test_no_rows_no_totals_is_feasible_empty_migration(self):
        result = migrate([], unit_configs(), [])
        self.assertTrue(result.feasible)
        self.assertEqual(result.details, ())
        self.assertEqual(result.totals, ())
        self.assertEqual(result.objective, 0)

    def test_no_rows_but_total_present_is_infeasible(self):
        totals = [
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 10),
            GroupTotal("ledger", LEDGER_KEY, 10),
        ]
        result = migrate([], unit_configs(), totals)
        self.assertFalse(result.feasible)
        self.assertTrue(result.conflicts)

    def test_node_budget_is_enforced(self):
        rows = [
            DetailRow(1, 5, 0, 9, "A", "m1"),
            DetailRow(2, 5, 0, 9, "A", "m1"),
            DetailRow(3, 5, 0, 9, "A", "m1"),
        ]
        totals = [
            GroupTotal("category", "A", 15),
            GroupTotal("month", "m1", 15),
            GroupTotal("ledger", LEDGER_KEY, 15),
        ]
        with self.assertRaises(BudgetExceeded):
            migrate(rows, unit_configs(), totals, node_budget=1)


class RecomputeTests(unittest.TestCase):
    def test_recomputed_totals_round_back_to_recorded(self):
        rows = [
            DetailRow(1, 12, 8, 16, "A", "m1"),
            DetailRow(2, 13, 8, 16, "A", "m2"),
            DetailRow(3, 9, 4, 14, "B", "m1"),
        ]
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_UP),
            "month": LevelConfig(5, MidpointRule.HALF_EVEN),
            "ledger": LevelConfig(20, MidpointRule.HALF_DOWN),
        }
        totals = [
            GroupTotal("category", "A", 30),
            GroupTotal("category", "B", 10),
            GroupTotal("month", "m1", 20),
            GroupTotal("month", "m2", 15),
            GroupTotal("ledger", LEDGER_KEY, 40),
        ]
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        seen = set()
        for rt in result.totals:
            self.assertTrue(rt.matches)
            seen.add((rt.level, rt.key))
            self.assertEqual(rt.recorded, dict(((t.level, t.key), t.recorded) for t in totals)[(rt.level, rt.key)])
        self.assertEqual(seen, {(t.level, t.key) for t in totals})
        # Raw sums are the actual migrated detail sums.
        values = {d.row_id: d.value for d in result.details}
        self.assertEqual(
            next(t.raw_sum for t in result.totals if t.level == "ledger"),
            sum(values.values()),
        )


if __name__ == "__main__":
    unittest.main()
