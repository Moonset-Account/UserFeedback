"""End-to-end acceptance tests on hand-checked synthetic calibration data.

Scenario ``ACCEPTANCE``
-----------------------
Three sites share one threshold pair, ``bias_limit = 2``.  Every expected
count below was derived by hand from the reachability rules and then confirmed
against the brute-force oracle in :mod:`_oracle`.

Sites and caps
    ``lobby`` cap 1, ``loading`` cap 1, ``annex`` cap 2.

Trials
    * lobby  impostor, interval 55..65, retry
    * lobby  genuine,  interval 60..92, retry
    * loading impostor, interval 55..65, retry
    * loading impostor, interval 55..65, retry
    * loading genuine,  interval 60..92, retry
    * annex  impostor, interval 40..58, retry
    * annex  impostor, interval 40..58, retry
    * annex  impostor, interval 40..58, retry
    * annex  genuine,  interval 62..95, single read

Threshold table (in priority order)::

    0: (68, 40)
    1: (85, 85)
    2: (70, 20)
    3: (90, 88)
    4: (60, 30)   <- infeasible: loading and annex cross their caps
    5: (72, 45)
"""

from __future__ import annotations

import unittest

from threshold_acceptance import (
    Interval,
    Site,
    Thresholds,
    Trial,
    evaluate_pair,
    evaluate_table,
    find_average_trap,
    solve,
)
from threshold_acceptance.errors import (
    ThresholdError,
    ThresholdSolveError,
)
from threshold_acceptance.optimise import CandidateResult

from _oracle import brute_site_counts


def acceptance_inputs():
    sites = [
        Site("lobby", 1),
        Site("loading", 1),
        Site("annex", 2),
    ]
    trials = [
        Trial("lobby", False, Interval(55, 65), 2),
        Trial("lobby", True, Interval(60, 92), 2),
        Trial("loading", False, Interval(55, 65), 2),
        Trial("loading", False, Interval(55, 65), 2),
        Trial("loading", True, Interval(60, 92), 2),
        Trial("annex", False, Interval(40, 58), 2),
        Trial("annex", False, Interval(40, 58), 2),
        Trial("annex", False, Interval(40, 58), 2),
        Trial("annex", True, Interval(62, 95), 1),
    ]
    table = [
        (68, 40),
        (85, 85),
        (70, 20),
        (90, 88),
        (60, 30),
        (72, 45),
    ]
    return sites, trials, table, 2


class AcceptanceTableTests(unittest.TestCase):
    def setUp(self):
        self.sites, self.trials, self.table, self.bias = acceptance_inputs()
        self.results = evaluate_table(
            self.sites, self.trials, self.table, self.bias
        )

    def test_expected_per_pair_counts(self):
        expected = [
            # index: (lobby FA,FR,M), (loading FA,FR,M), (annex FA,FR,M)
            ((68, 40), (0, 0, 2), (0, 0, 3), (0, 0, 4), True),
            ((85, 85), (0, 1, 0), (0, 1, 0), (0, 0, 1), True),
            ((70, 20), (0, 0, 2), (0, 0, 3), (0, 0, 4), True),
            ((90, 88), (0, 1, 1), (0, 1, 1), (0, 0, 1), True),
            ((60, 30), (1, 0, 2), (2, 0, 3), (3, 0, 3), False),
            ((72, 45), (0, 0, 2), (0, 0, 3), (0, 0, 4), True),
        ]
        for result, (pair, a, b, c, feasible) in zip(self.results, expected):
            with self.subTest(index=result.index, pair=pair):
                self.assertEqual(tuple(result.thresholds), pair)
                self.assertEqual(
                    (result.site("lobby").false_accepts,
                     result.site("lobby").false_rejects,
                     result.site("lobby").manual_reviews),
                    a,
                )
                self.assertEqual(
                    (result.site("loading").false_accepts,
                     result.site("loading").false_rejects,
                     result.site("loading").manual_reviews),
                    b,
                )
                self.assertEqual(
                    (result.site("annex").false_accepts,
                     result.site("annex").false_rejects,
                     result.site("annex").manual_reviews),
                    c,
                )
                self.assertIs(result.feasible, feasible)

    def test_counts_match_brute_force_oracle(self):
        for result in self.results:
            for site in ("lobby", "loading", "annex"):
                expected = brute_site_counts(
                    self.trials, site, result.thresholds, self.bias
                )
                stats = result.site(site)
                self.assertEqual(
                    (stats.false_accepts, stats.false_rejects,
                     stats.manual_reviews),
                    expected,
                    msg=f"{site} under {tuple(result.thresholds)}",
                )

    def test_table_order_preserved(self):
        self.assertEqual(
            [tuple(r.thresholds) for r in self.results],
            self.table,
        )
        self.assertEqual([r.index for r in self.results],
                         list(range(len(self.table))))


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.sites, self.trials, self.table, self.bias = acceptance_inputs()

    def test_minimises_max_manual_reviews(self):
        choice = solve(self.sites, self.trials, self.table, self.bias)
        # (85, 85) and (90, 88) both achieve the minimum of 1.
        self.assertEqual(choice.max_manual_reviews, 1)
        # Ties break by table order, so (85, 85) wins over (90, 88).
        self.assertEqual(choice.index, 1)
        self.assertEqual(tuple(choice.thresholds), (85, 85))
        self.assertTrue(choice.feasible)

    def test_infeasible_pair_is_not_selected(self):
        results = evaluate_table(self.sites, self.trials, self.table, self.bias)
        self.assertFalse(results[4].feasible)
        # lobby hits its cap exactly (1 <= 1 is still within); loading and
        # annex strictly exceed theirs.
        self.assertEqual(
            [s.name for s in results[4].sites_over_cap],
            ["loading", "annex"],
        )
        choice = solve(self.sites, self.trials, self.table, self.bias)
        self.assertNotEqual(choice.index, 4)

    def test_witness_attains_objective(self):
        choice = solve(self.sites, self.trials, self.table, self.bias)
        self.assertEqual(
            choice.realised_max_manual_reviews(), choice.max_manual_reviews
        )
        realised = choice.realised_counts()
        for stats in choice.sites:
            bucket = realised[stats.name]
            self.assertEqual(bucket["manual_reviews"], stats.manual_reviews)

    def test_witness_evidence_is_replayable(self):
        # Re-derive each witness's decision from its effective readings.
        from threshold_acceptance import decide

        choice = solve(self.sites, self.trials, self.table, self.bias)
        for item in choice.witness:
            self.assertIn(item.raw_readings[0], item.trial.interval)
            for value in item.raw_readings:
                self.assertIn(value, item.trial.interval)
            self.assertGreaterEqual(item.bias, -self.bias)
            self.assertLessEqual(item.bias, self.bias)
            self.assertEqual(
                item.effective_readings,
                tuple(v + item.bias for v in item.raw_readings),
            )
            self.assertIs(
                decide(item.effective_readings, choice.thresholds),
                item.decision,
            )

    def test_no_feasible_pair_raises(self):
        sites = [Site("only", 0)]
        trials = [Trial("only", False, Interval(70, 90), 2)]
        with self.assertRaises(ThresholdSolveError):
            solve(sites, trials, [(70, 40)], 0)


class TieBreakTests(unittest.TestCase):
    def test_first_equal_objective_wins(self):
        sites = [Site("s", 1)]
        # Interval entirely above the accept line for these pairs: no trial
        # can reach manual review, so all three objectives are 0.
        trials = [Trial("s", True, Interval(80, 90), 2)]
        table = [(75, 50), (76, 50), (77, 50)]
        results = evaluate_table(sites, trials, table, 0)
        self.assertEqual(
            [r.max_manual_reviews for r in results], [0, 0, 0]
        )
        choice = solve(sites, trials, table, 0)
        self.assertEqual(choice.index, 0)
        self.assertEqual(tuple(choice.thresholds), (75, 50))

    def test_later_entry_wins_when_strictly_better(self):
        sites = [Site("s", 1)]
        trials = [Trial("s", True, Interval(60, 90), 2)]
        # A reject line of 75 leaves a manual band between 75 and accept;
        # raising the reject line to the accept line removes that band, so
        # the later entry is strictly better.
        table = [(75, 50), (75, 75)]
        results = evaluate_table(sites, trials, table, 0)
        self.assertGreater(
            results[0].max_manual_reviews, results[1].max_manual_reviews
        )
        choice = solve(sites, trials, table, 0)
        self.assertEqual(choice.index, 1)


class AverageTrapTests(unittest.TestCase):
    """The per-site rule catches what a pooled average would let through."""

    def build(self):
        # gamma is one site with several similar impostors; alpha and beta
        # have none reachable.  Under a low accept line gamma alone crosses.
        sites = [Site("alpha", 2), Site("beta", 2), Site("gamma", 2)]
        trials = [
            Trial("alpha", False, Interval(30, 50), 2),
            Trial("beta", False, Interval(30, 50), 2),
            Trial("gamma", False, Interval(52, 66), 2),
            Trial("gamma", False, Interval(52, 66), 2),
            Trial("gamma", False, Interval(52, 66), 2),
            Trial("alpha", True, Interval(60, 90), 2),
            Trial("beta", True, Interval(60, 90), 2),
            Trial("gamma", True, Interval(60, 90), 2),
        ]
        return sites, trials, [(60, 40), (70, 45)], 2

    def test_average_passes_but_single_site_crosses(self):
        sites, trials, table, bias = self.build()
        results = evaluate_table(sites, trials, table, bias)
        low = results[0]
        self.assertFalse(low.feasible)
        self.assertTrue(low.average_passes_but_site_crosses)
        # Pooled mean is within the mean cap ...
        self.assertLessEqual(low.mean_false_accepts, low.mean_false_accept_cap)
        # ... yet gamma alone blows its individual cap.
        self.assertEqual(
            [s.name for s in low.sites_over_cap], ["gamma"]
        )
        self.assertGreater(
            low.site("gamma").false_accepts,
            low.site("gamma").max_false_accepts,
        )

    def test_trap_witness_reproduces_crossing_site(self):
        sites, trials, table, bias = self.build()
        trap = find_average_trap(sites, trials, table, bias)
        self.assertIsNotNone(trap)
        self.assertEqual(tuple(trap.candidate.thresholds), (60, 40))
        self.assertEqual(trap.crossing_site.name, "gamma")

        realised = trap.realised_counts()
        # The witness drives every reachable gamma impostor to accept ...
        self.assertEqual(realised["gamma"]["false_accepts"], 3)
        self.assertGreater(
            realised["gamma"]["false_accepts"],
            trap.crossing_site.max_false_accepts,
        )
        # ... while alpha and beta stay clean, so a pooled view looks fine.
        self.assertEqual(realised["alpha"]["false_accepts"], 0)
        self.assertEqual(realised["beta"]["false_accepts"], 0)
        for item in trap.witness:
            for value in item.raw_readings:
                self.assertIn(value, item.trial.interval)
            self.assertLessEqual(abs(item.bias), bias)

    def test_solver_rejects_trap_pair_and_picks_safe_one(self):
        sites, trials, table, bias = self.build()
        choice = solve(sites, trials, table, bias)
        self.assertEqual(choice.index, 1)
        self.assertEqual(tuple(choice.thresholds), (70, 45))
        self.assertTrue(choice.feasible)
        self.assertEqual(choice.site("gamma").false_accepts, 0)

    def test_no_trap_returns_none(self):
        sites = [Site("s", 1)]
        trials = [Trial("s", False, Interval(40, 45), 2)]
        trap = find_average_trap(sites, trials, [(80, 60)], 0)
        self.assertIsNone(trap)


class MaxNotMeanTests(unittest.TestCase):
    """The objective is the largest per-site count, not the average one.

    This scenario separates the two rules: every feasible pair has a largest
    manual-review count of 1, so the minimax rule keeps the first table entry,
    whereas minimising the *mean* manual reviews would pick the last entry.
    """

    def build(self):
        sites = [Site("s0", 2), Site("s1", 2), Site("s2", 1)]
        trials = [
            Trial("s0", False, Interval(50, 60), 2),
            Trial("s1", False, Interval(70, 95), 2),
            Trial("s2", True, Interval(30, 50), 1),
        ]
        table = [(65, 35), (65, 30), (75, 45), (65, 55), (45, 30)]
        return sites, trials, table, 2

    def test_all_feasible_maximums_are_equal(self):
        sites, trials, table, bias = self.build()
        results = evaluate_table(sites, trials, table, bias)
        self.assertTrue(all(r.feasible for r in results))
        self.assertEqual([r.max_manual_reviews for r in results], [1] * 5)
        # The last entry has the lowest mean, but not a lower maximum.
        means = [r.mean_manual_reviews for r in results]
        self.assertEqual(min(means), means[4])
        self.assertLess(means[4], means[0])

    def test_minimax_keeps_first_entry(self):
        sites, trials, table, bias = self.build()
        choice = solve(sites, trials, table, bias)
        self.assertEqual(choice.index, 0)
        self.assertEqual(tuple(choice.thresholds), (65, 35))
        self.assertEqual(choice.max_manual_reviews, 1)


class InputValidationTests(unittest.TestCase):
    def test_duplicate_site_names(self):
        with self.assertRaises(ThresholdError):
            evaluate_table(
                [Site("a", 1), Site("a", 1)],
                [],
                [(70, 40)],
                0,
            )

    def test_unknown_site_reference(self):
        with self.assertRaises(ThresholdError):
            evaluate_table(
                [Site("a", 1)],
                [Trial("b", True, Interval(0, 10), 2)],
                [(70, 40)],
                0,
            )

    def test_empty_table_rejected(self):
        with self.assertRaises(ThresholdError):
            evaluate_table([Site("a", 1)], [], [], 0)

    def test_negative_bias_limit_rejected(self):
        with self.assertRaises(ThresholdError):
            evaluate_table([Site("a", 1)], [], [(70, 40)], -1)

    def test_bad_interval_rejected(self):
        with self.assertRaises(ThresholdError):
            Interval(10, 9)

    def test_bad_table_entry_rejected(self):
        with self.assertRaises(ThresholdError):
            evaluate_table([Site("a", 1)], [], [(70,)], 0)
        with self.assertRaises(ThresholdError):
            evaluate_table([Site("a", 1)], [], [(40, 70)], 0)  # reject > accept


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
