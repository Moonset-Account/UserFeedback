"""Larger interleaved synthetic instances and stronger invariants."""

import random
import unittest

from amount_migration import (
    LEDGER_KEY,
    DetailRow,
    GroupTotal,
    LevelConfig,
    MidpointRule,
    migrate,
    round_to_scale,
    sum_is_consistent,
)


class InterleavingTests(unittest.TestCase):
    def test_six_rows_three_levels_all_totals_round_back(self):
        rule = MidpointRule.HALF_EVEN
        configs = {
            "category": LevelConfig(10, rule),
            "month": LevelConfig(6, rule),
            "ledger": LevelConfig(25, rule),
        }
        rows = [
            DetailRow(1, 12, 5, 20, "A", "2026-01"),
            DetailRow(2, 17, 10, 25, "A", "2026-02"),
            DetailRow(3, 8, 3, 15, "A", "2026-01"),
            DetailRow(4, 22, 15, 30, "B", "2026-02"),
            DetailRow(5, 6, 0, 12, "B", "2026-01"),
            DetailRow(6, 14, 8, 20, "B", "2026-02"),
        ]
        # Build recorded totals from a deliberately perturbed but feasible
        # target assignment, so every layered total is jointly satisfiable.
        target = [13, 16, 9, 24, 5, 14]
        values = {r.row_id: v for r, v in zip(rows, target)}

        def raw(level, key):
            total = 0
            for r in rows:
                if level == "category" and r.category == key:
                    total += values[r.row_id]
                elif level == "month" and r.month == key:
                    total += values[r.row_id]
                elif level == "ledger":
                    total += values[r.row_id]
            return total

        totals = []
        for level, keys in (
            ("category", ["A", "B"]),
            ("month", ["2026-01", "2026-02"]),
            ("ledger", [LEDGER_KEY]),
        ):
            cfg = configs[level]
            for key in keys:
                totals.append(
                    GroupTotal(
                        level,
                        key,
                        round_to_scale(raw(level, key), cfg.scale, cfg.rule),
                    )
                )

        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.details), len(rows))

        # Invariant 1: every value lies inside its own candidate range.
        by_id = {d.row_id: d for d in result.details}
        for r in rows:
            self.assertTrue(r.candidate_low <= by_id[r.row_id].value <= r.candidate_high)

        # Invariant 2: every recomputed total reproduces the recorded value.
        self.assertEqual(len(result.totals), len(totals))
        for rt in result.totals:
            self.assertTrue(rt.matches)
            self.assertTrue(
                sum_is_consistent(
                    rt.raw_sum, rt.recorded, rt.scale, rt.rule
                )
            )

        # Invariant 3: recomputed raw sums equal the actual detail sums.
        for level, key in (
            ("category", "A"),
            ("category", "B"),
            ("month", "2026-01"),
            ("month", "2026-02"),
            ("ledger", LEDGER_KEY),
        ):
            rt = next(t for t in result.totals if t.level == level and t.key == key)
            expected = sum(
                by_id[r.row_id].value
                for r in rows
                if (level == "category" and r.category == key)
                or (level == "month" and r.month == key)
                or level == "ledger"
            )
            self.assertEqual(rt.raw_sum, expected)

        # Invariant 4: the objective equals the summed absolute deviation.
        self.assertEqual(
            result.objective,
            sum(abs(by_id[r.row_id].value - r.reference) for r in rows),
        )

    def test_shared_detail_three_way_interleaving(self):
        # Two rows participate in overlapping groups; one value must satisfy
        # all three levels simultaneously (no per-level independent adjustment).
        rule = MidpointRule.HALF_UP
        configs = {
            "category": LevelConfig(10, rule),
            "month": LevelConfig(4, rule),
            "ledger": LevelConfig(8, rule),
        }
        rows = [
            DetailRow(1, 9, 0, 40, "A", "m1"),
            DetailRow(2, 7, 0, 40, "A", "m1"),
        ]
        # Choose totals that pin the shared sum into a narrow common window.
        totals = [
            GroupTotal("category", "A", 20),   # sum in [15, 24]
            GroupTotal("month", "m1", 16),     # sum in [15, 17]
            GroupTotal("ledger", LEDGER_KEY, 16),  # sum in [13, 19]
        ]
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        s = sum(d.value for d in result.details)
        self.assertIn(s, (15, 16, 17))
        for rt in result.totals:
            self.assertEqual(rt.raw_sum, s)  # one shared sum, reused per level
            self.assertTrue(rt.matches)

    def test_random_feasible_instances_stay_consistent(self):
        rng = random.Random(424242)
        for _ in range(25):
            n = rng.randint(2, 6)
            rule = rng.choice(list(MidpointRule))
            configs = {
                "category": LevelConfig(rng.choice([1, 2, 5, 10]), rule),
                "month": LevelConfig(rng.choice([1, 3, 4, 7]), rule),
                "ledger": LevelConfig(rng.choice([1, 8, 12, 20]), rule),
            }
            cats = ["A", "B", "C"][: rng.randint(1, 3)]
            months = ["m1", "m2", "m3"][: rng.randint(1, 3)]
            rows = []
            for rid in range(1, n + 1):
                ref = rng.randint(0, 20)
                spread = rng.randint(0, 4)
                rows.append(
                    DetailRow(
                        rid,
                        ref,
                        max(0, ref - spread),
                        ref + spread,
                        rng.choice(cats),
                        rng.choice(months),
                    )
                )
            target = [
                rng.randint(r.candidate_low, r.candidate_high) for r in rows
            ]
            values = {r.row_id: v for r, v in zip(rows, target)}
            totals = []
            for level, keys in (
                ("category", sorted(set(r.category for r in rows))),
                ("month", sorted(set(r.month for r in rows))),
                ("ledger", [LEDGER_KEY]),
            ):
                cfg = configs[level]
                for key in keys:
                    raw = sum(
                        values[r.row_id]
                        for r in rows
                        if (level == "category" and r.category == key)
                        or (level == "month" and r.month == key)
                        or level == "ledger"
                    )
                    totals.append(
                        GroupTotal(
                            level,
                            key,
                            round_to_scale(raw, cfg.scale, cfg.rule),
                        )
                    )
            result = migrate(rows, configs, totals)
            self.assertTrue(result.feasible)
            for rt in result.totals:
                self.assertTrue(rt.matches)


class EmptyGroupConflictTests(unittest.TestCase):
    def test_total_without_any_detail_is_explained(self):
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_UP),
            "month": LevelConfig(5, MidpointRule.HALF_UP),
            "ledger": LevelConfig(20, MidpointRule.HALF_UP),
        }
        totals = [
            GroupTotal("category", "GHOST", 10),
            GroupTotal("month", "m1", 5),
            GroupTotal("ledger", LEDGER_KEY, 20),
        ]
        result = migrate([], configs, totals)
        self.assertFalse(result.feasible)
        self.assertTrue(result.conflicts)
        # Every reported conflict must be a group total (no rows exist).
        self.assertTrue(
            all(c.kind == "group_total" for c in result.conflicts)
        )
        # The three empty-group totals are mutually redundant; a self-minimal
        # MUS keeps a single non-zero recorded total (the empty sum is 0).
        self.assertEqual(len(result.conflicts), 1)
        self.assertNotEqual(result.conflicts[0].recorded, 0)


if __name__ == "__main__":
    unittest.main()
