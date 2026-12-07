"""End-to-end migration tests, including an exhaustive oracle."""

import itertools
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

LEVEL_NAMES = ("category", "month", "ledger")


def brute_force(rows, level_configs, totals):
    """Exhaustive reference solution for tiny instances.

    Returns ``(assignment_tuple_or_None, objective_or_None)`` where the
    assignment follows ``row_id`` order, minimizes total absolute deviation
    and breaks ties lexicographically.
    """
    rows = sorted(rows, key=lambda r: r.row_id)
    domains = [range(r.candidate_low, r.candidate_high + 1) for r in rows]
    total_index = {(t.level, t.key): t for t in totals}

    def groups_of(rid):
        row = rows[rid]
        keys = {
            ("category", row.category),
            ("month", row.month),
            ("ledger", LEDGER_KEY),
        }
        return [gk for gk in keys if gk in total_index]

    best = None
    best_obj = None
    for values in itertools.product(*domains):
        sums = {}
        for i, v in enumerate(values):
            for gk in groups_of(i):
                sums[gk] = sums.get(gk, 0) + v
        ok = True
        for gk, raw in sums.items():
            t = total_index[gk]
            cfg = level_configs[gk[0]]
            if not sum_is_consistent(raw, t.recorded, cfg.scale, cfg.rule):
                ok = False
                break
        if not ok:
            continue
        obj = sum(abs(v - rows[i].reference) for i, v in enumerate(values))
        if best_obj is None or obj < best_obj or (obj == best_obj and values < best):
            best_obj = obj
            best = values
    return best, best_obj


def basic_configs(rule=MidpointRule.HALF_UP):
    return {
        "category": LevelConfig(10, rule),
        "month": LevelConfig(5, rule),
        "ledger": LevelConfig(20, rule),
    }


class FeasibleMigrationTests(unittest.TestCase):
    def test_simple_feasible_instance_matches_oracle(self):
        rows = [
            DetailRow(1, 12, 8, 16, "A", "2026-01"),
            DetailRow(2, 18, 14, 22, "A", "2026-01"),
            DetailRow(3, 7, 4, 10, "B", "2026-02"),
        ]
        totals = [
            GroupTotal("category", "A", 30),
            GroupTotal("category", "B", 10),
            GroupTotal("month", "2026-01", 30),
            GroupTotal("month", "2026-02", 10),
            GroupTotal("ledger", LEDGER_KEY, 40),
        ]
        result = migrate(rows, basic_configs(), totals)
        self.assertTrue(result.feasible)
        expected, expected_obj = brute_force(rows, basic_configs(), totals)
        self.assertIsNotNone(expected)
        self.assertEqual(tuple(d.value for d in result.details), expected)
        self.assertEqual(result.objective, expected_obj)
        # Every recomputed total must reproduce the recorded old total.
        for rt in result.totals:
            self.assertTrue(rt.matches, rt)

    def test_reference_values_are_kept_when_consistent(self):
        rows = [
            DetailRow(10, 10, 0, 20, "A", "m1"),
            DetailRow(11, 20, 0, 30, "A", "m2"),
            DetailRow(12, 30, 0, 40, "B", "m1"),
        ]
        totals = [
            GroupTotal("category", "A", 30),
            GroupTotal("category", "B", 30),
            GroupTotal("month", "m1", 40),
            GroupTotal("month", "m2", 20),
            GroupTotal("ledger", LEDGER_KEY, 60),
        ]
        result = migrate(rows, basic_configs(), totals)
        self.assertTrue(result.feasible)
        self.assertEqual(result.objective, 0)
        self.assertEqual(
            [d.value for d in result.details], [10, 20, 30]
        )

    def test_lexicographic_tie_break_on_row_order(self):
        # Two rows, each may move by one unit; a total forces exactly one unit
        # of deviation, so both (ref+1, ref) and (ref, ref+1) are optimal.
        rows = [
            DetailRow(1, 10, 9, 11, "A", "m1"),
            DetailRow(2, 10, 9, 11, "A", "m1"),
        ]
        totals = [
            GroupTotal("category", "A", 20),
            GroupTotal("month", "m1", 20),
            GroupTotal("ledger", LEDGER_KEY, 20),
        ]
        configs = {
            "category": LevelConfig(1, MidpointRule.HALF_UP),
            "month": LevelConfig(1, MidpointRule.HALF_UP),
            "ledger": LevelConfig(1, MidpointRule.HALF_UP),
        }
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        # Reference sum 20 already satisfies scale-1 totals exactly: zero move.
        self.assertEqual([d.value for d in result.details], [10, 10])

        # Now force sum 21 while keeping objective 1 in two symmetric ways.
        totals2 = [
            GroupTotal("category", "A", 21),
            GroupTotal("month", "m1", 21),
            GroupTotal("ledger", LEDGER_KEY, 21),
        ]
        result2 = migrate(rows, configs, totals2)
        self.assertTrue(result2.feasible)
        self.assertEqual(result2.objective, 1)
        # Row-order lexicographic minimum among the two optima (11,10) and
        # (10,11): 10 < 11 at the first position, so the smaller first row.
        self.assertEqual(
            [d.value for d in result2.details], [10, 11]
        )
        expected, obj = brute_force(rows, configs, totals2)
        self.assertEqual(tuple(d.value for d in result2.details), expected)
        self.assertEqual(obj, 1)

    def test_shared_details_cannot_be_adjusted_twice(self):
        # The single row feeds all three levels at once; its value must round
        # to three different recorded totals simultaneously.
        rows = [DetailRow(1, 13, 0, 40, "A", "m1")]
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_UP),   # 13 -> 10
            "month": LevelConfig(5, MidpointRule.HALF_UP),      # 13 -> 15
            "ledger": LevelConfig(20, MidpointRule.HALF_UP),    # 13 -> 20
        }
        totals = [
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 15),
            GroupTotal("ledger", LEDGER_KEY, 20),
        ]
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        value = result.details[0].value
        self.assertEqual(len({value}), 1)  # one shared value
        for rt in result.totals:
            self.assertTrue(rt.matches)
        # x in [11..14] (cat), [13..17] (month), [10..19] (ledger) -> 13 or 14
        self.assertIn(value, (13, 14))
        self.assertEqual(value, 13)  # reference itself is feasible

    def test_half_even_endpoint_forces_interior_value(self):
        rows = [
            DetailRow(1, 5, 0, 20, "A", "m1"),
            DetailRow(2, 0, 0, 20, "A", "m1"),
        ]
        configs = {
            "category": LevelConfig(10, MidpointRule.HALF_EVEN),
            "month": LevelConfig(1, MidpointRule.HALF_EVEN),
            "ledger": LevelConfig(1, MidpointRule.HALF_EVEN),
        }
        totals = [
            # Recorded 10 has an odd quotient: raw sum 5 is its excluded
            # left endpoint; the month/ledger totals force sums >= 6.
            GroupTotal("category", "A", 10),
            GroupTotal("month", "m1", 6),
            GroupTotal("ledger", LEDGER_KEY, 6),
        ]
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        raw = sum(d.value for d in result.details)
        self.assertEqual(raw, 6)  # excluded tie 5 cannot be used
        expected, obj = brute_force(rows, configs, totals)
        self.assertEqual(tuple(d.value for d in result.details), expected)
        self.assertEqual(result.objective, obj)

    def test_half_up_and_half_down_midpoint_difference(self):
        rows = [DetailRow(1, 5, 5, 5, "A", "m1")]
        totals_cat = [
            GroupTotal("category", "A", 0),
            GroupTotal("month", "m1", 5),
            GroupTotal("ledger", LEDGER_KEY, 5),
        ]
        configs_up = {
            "category": LevelConfig(10, MidpointRule.HALF_UP),
            "month": LevelConfig(1, MidpointRule.HALF_UP),
            "ledger": LevelConfig(1, MidpointRule.HALF_UP),
        }
        configs_down = {
            "category": LevelConfig(10, MidpointRule.HALF_DOWN),
            "month": LevelConfig(1, MidpointRule.HALF_DOWN),
            "ledger": LevelConfig(1, MidpointRule.HALF_DOWN),
        }
        # half-up: 5 rounds to 10 -> recorded 0 is infeasible.
        self.assertFalse(migrate(rows, configs_up, totals_cat).feasible)
        # half-down: 5 rounds to 0 -> feasible.
        self.assertTrue(migrate(rows, configs_down, totals_cat).feasible)

    def test_odd_scale_half_even_matches_oracle(self):
        rule = MidpointRule.HALF_EVEN
        configs = {
            "category": LevelConfig(7, rule),
            "month": LevelConfig(3, rule),
            "ledger": LevelConfig(11, rule),
        }
        rows = [
            DetailRow(1, 8, 4, 12, "A", "m1"),
            DetailRow(2, 9, 5, 13, "A", "m2"),
            DetailRow(3, 6, 2, 10, "B", "m1"),
        ]
        # Totals derived from the reference values themselves: each raw sum
        # rounds to a multiple under the odd scale (no integer midpoint).
        totals = [
            GroupTotal("category", "A", 14),   # raw 17 -> 14
            GroupTotal("category", "B", 7),    # raw 6 -> 7
            GroupTotal("month", "m1", 15),     # raw 14 -> 15
            GroupTotal("month", "m2", 9),      # raw 9 -> 9
            GroupTotal("ledger", LEDGER_KEY, 22),  # raw 23 -> 22
        ]
        result = migrate(rows, configs, totals)
        self.assertTrue(result.feasible)
        expected, obj = brute_force(rows, configs, totals)
        self.assertIsNotNone(expected)
        self.assertEqual(tuple(d.value for d in result.details), expected)
        self.assertEqual(result.objective, obj)
        for rt in result.totals:
            self.assertTrue(rt.matches)

    def test_odd_scale_infeasible_instance_reports_conflicts(self):
        rule = MidpointRule.HALF_EVEN
        configs = {
            "category": LevelConfig(7, rule),
            "month": LevelConfig(3, rule),
            "ledger": LevelConfig(11, rule),
        }
        rows = [
            DetailRow(1, 8, 4, 12, "A", "m1"),
            DetailRow(2, 9, 5, 13, "A", "m2"),
            DetailRow(3, 6, 2, 10, "B", "m1"),
        ]
        totals = [
            GroupTotal("category", "A", 21),
            GroupTotal("category", "B", 7),
            GroupTotal("month", "m1", 15),
            GroupTotal("month", "m2", 6),
            GroupTotal("ledger", LEDGER_KEY, 33),
        ]
        result = migrate(rows, configs, totals)
        self.assertFalse(result.feasible)
        self.assertTrue(result.conflicts)
        expected, _ = brute_force(rows, configs, totals)
        self.assertIsNone(expected)


class OraclePropertyTests(unittest.TestCase):
    def test_random_instances_match_exhaustive_oracle(self):
        rng = random.Random(20261208)
        rules = list(MidpointRule)
        for trial in range(40):
            n = rng.randint(1, 4)
            rule = rng.choice(rules)
            scales = rng.sample([1, 2, 3, 4, 5, 6, 7, 10], 3)
            configs = {
                level: LevelConfig(s, rule)
                for level, s in zip(LEVEL_NAMES, scales)
            }
            cats = ["A", "B"][: rng.randint(1, 2)]
            months = ["m1", "m2"][: rng.randint(1, 2)]
            rows = []
            for rid in range(1, n + 1):
                ref = rng.randint(0, 12)
                spread = rng.randint(0, 3)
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
            # Build totals from a random target assignment so feasible
            # instances are common; also occasionally keep them as-is.
            target = [
                rng.randint(r.candidate_low, r.candidate_high) for r in rows
            ]
            totals = []
            for level in LEVEL_NAMES:
                cfg = configs[level]
                keys = sorted(
                    {
                        ("category", r.category)[1]
                        if level == "category"
                        else (r.month if level == "month" else LEDGER_KEY)
                        for r in rows
                    }
                )
                for key in keys:
                    raw = sum(
                        target[i]
                        for i, r in enumerate(rows)
                        if (level == "category" and r.category == key)
                        or (level == "month" and r.month == key)
                        or level == "ledger"
                    )
                    recorded = round_to_scale(raw, cfg.scale, cfg.rule)
                    totals.append(GroupTotal(level, key, recorded))
            result = migrate(rows, configs, totals)
            expected, obj = brute_force(rows, configs, totals)
            if expected is None:
                self.assertFalse(result.feasible)
                self.assertTrue(result.conflicts)
            else:
                self.assertTrue(result.feasible)
                self.assertEqual(
                    tuple(d.value for d in result.details), expected
                )
                self.assertEqual(result.objective, obj)
                for rt in result.totals:
                    self.assertTrue(rt.matches)


if __name__ == "__main__":
    unittest.main()
