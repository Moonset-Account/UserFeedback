"""The required 20+ carrier verification: the tier-by-tier local-minimum-
marginal greedy can miss a strictly better whole-line throughput, while the
exact configurator finds it.  Also covers table-segment replacement followed
by recomputation and the adjacency-coordinated (D=0) greedy trap."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _support import assert_feasible, dense_integer_oracle_no_bands, random_problem  # noqa: E402
from line_configurator import (  # noqa: E402
    Carrier,
    ConfigProblem,
    LineConfigurator,
    PowerTable,
    build_counterexample,
    compare_strategies,
    demo_summary,
    greedy_run,
    solve_exact,
    solve_pareto,
    solve_sparse,
)
from line_configurator.demo import (  # noqa: E402
    EXPECTED_EXACT_BITS,
    EXPECTED_EXACT_LEVELS,
    EXPECTED_EXACT_POWER,
    EXPECTED_GAP_BITS,
    EXPECTED_GREEDY_BITS,
    EXPECTED_GREEDY_LEVELS,
    EXPECTED_GREEDY_POWER,
    N_ORDINARY,
)


class TestCanonicalCounterexample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.problem = build_counterexample()
        cls.exact = solve_exact(cls.problem)
        cls.report = greedy_run(cls.problem)
        cls.greedy = cls.report.solution

    def test_table_has_more_than_twenty_carriers(self):
        self.assertEqual(self.problem.n, N_ORDINARY + 1)
        self.assertGreaterEqual(self.problem.n, 21)
        # Position 0 is the special non-convex carrier (lowest frequency).
        self.assertEqual(self.problem.carriers[0].name, "special-nonconvex")
        self.assertEqual(len(self.problem.carriers[0].table), 11)  # tiers 0..10
        self.assertEqual(len(self.problem.carriers[1].table), 5)    # tiers 0..4

    def test_exact_frozen_outcome_and_tiebreak_vector(self):
        self.assertEqual(self.exact.bits, EXPECTED_EXACT_BITS)
        self.assertEqual(self.exact.power, EXPECTED_EXACT_POWER)
        self.assertEqual(self.exact.levels, EXPECTED_EXACT_LEVELS)
        self.assertEqual(self.exact.status, "optimal")
        # Default backend is the Pareto DP; the sparse backend agrees too.
        self.assertEqual(self.exact.method, "exact-pareto-dp")
        assert_feasible(self.problem, self.exact)

    def test_all_backends_and_independent_oracle_confirm_optimum(self):
        self.assertEqual(solve_sparse(self.problem).levels, EXPECTED_EXACT_LEVELS)
        self.assertEqual(solve_pareto(self.problem).levels, EXPECTED_EXACT_LEVELS)
        # Independent 1-D integer budget DP (adjacency cap D=100 is vacuous:
        # no assignment can differ by more than 10).
        max_bits, min_power = dense_integer_oracle_no_bands(self.problem)
        self.assertEqual((max_bits, min_power),
                         (EXPECTED_EXACT_BITS, EXPECTED_EXACT_POWER))

    def test_greedy_local_heuristic_misses_throughput(self):
        self.assertEqual(self.greedy.bits, EXPECTED_GREEDY_BITS)
        self.assertEqual(self.greedy.power, EXPECTED_GREEDY_POWER)
        self.assertEqual(self.greedy.levels, EXPECTED_GREEDY_LEVELS)
        self.assertEqual(self.report.n_steps, EXPECTED_GREEDY_BITS)  # +1 bit/step
        # The greedy never crosses the special carrier's large first-tier cost.
        self.assertEqual(self.greedy.levels[0], 0)
        self.assertTrue(all(step.carrier != 0 for step in self.report.steps))
        assert_feasible(self.problem, self.greedy)
        self.assertLess(self.greedy.bits, self.exact.bits)
        self.assertEqual(self.exact.bits - self.greedy.bits, EXPECTED_GAP_BITS)
        self.assertGreaterEqual(EXPECTED_GAP_BITS, 1)

    def test_compare_strategies_reports_gap(self):
        cmp = compare_strategies(self.problem)
        self.assertEqual(cmp.gap_bits, EXPECTED_GAP_BITS)
        self.assertFalse(cmp.greedy_is_optimal)
        self.assertEqual(cmp.exact.levels, EXPECTED_EXACT_LEVELS)

    def test_demo_summary_text_records_gap(self):
        summary = demo_summary(self.problem)
        text = summary.as_text()
        self.assertIn("24-carrier", text)
        self.assertIn(f"{EXPECTED_EXACT_BITS} bits/symbol", text)
        self.assertIn(f"{EXPECTED_GREEDY_BITS} bits/symbol", text)
        self.assertIn(f"gap      : {EXPECTED_GAP_BITS} bit(s)/symbol", text)


class TestTableReplacementRecompute(unittest.TestCase):
    def test_replace_whole_table_with_convex_one_closes_gap(self):
        cfg = LineConfigurator(build_counterexample())
        before = cfg.solve()
        self.assertEqual(before.bits, EXPECTED_EXACT_BITS)
        self.assertIsNotNone(cfg.last_solution)

        # Replace the non-convex special table with a convex linear table whose
        # first tier is cheap: the local greedy can now cross every tier.
        cfg.replace_table(0, PowerTable(powers=list(range(11))))
        after = cfg.solve()
        cmp = cfg.compare()  # recomputes exact + greedy and refreshes last_solution
        self.assertEqual(after.bits, 75)
        self.assertEqual(after.power, 399)
        self.assertEqual(cmp.greedy.bits, after.bits)
        self.assertEqual(cmp.gap_bits, 0)  # throughput gap disappears
        # Exact tie-break still yields the lex-smallest arrangement: the four
        # level-2 ordinary carriers occupy the earliest ordinary positions.
        self.assertEqual(after.levels, (10,) + (2,) * 4 + (3,) * 19)
        # The facade caches the latest recomputed solution with equal values.
        self.assertEqual(cfg.last_solution.levels, after.levels)
        self.assertEqual(cfg.last_solution.bits, after.bits)

    def test_replace_table_segment_then_recompute(self):
        cfg = LineConfigurator(build_counterexample())
        cfg.solve()
        # Re-measure the special carrier's tail segment (tiers 2..10) with
        # flat measured power 20 for every row: the optimum improves to 74.
        cfg.replace_table_segment(0, 2, [20] * 9)
        sol = cfg.solve()
        self.assertEqual(sol.bits, 74)
        self.assertEqual(sol.power, 397)
        self.assertEqual(sol.levels[0], 10)
        assert_feasible(cfg.problem, sol)
        # The greedy still stalls at the activation hurdle -> gap widens to 9.
        report = greedy_run(cfg.problem)
        self.assertEqual(report.solution.bits, 65)
        self.assertEqual(sol.bits - report.solution.bits, 9)

    def test_bulk_replace_tables_returns_updated_problem(self):
        p = build_counterexample()
        p2 = p.with_tables({
            0: PowerTable(powers=list(range(11))),
            23: PowerTable(powers=[0, 1, 1, 1, 1]),
        })
        self.assertIsNot(p2, p)
        self.assertEqual(p2.carriers[0].table.power(10), 10)
        self.assertEqual(p2.carriers[23].table.power(4), 1)
        sol = solve_exact(p2)
        assert_feasible(p2, sol)
        self.assertGreaterEqual(sol.bits, EXPECTED_EXACT_BITS)

    def test_replace_does_not_mutate_original_problem(self):
        p = build_counterexample()
        original_special = p.carriers[0].table
        cfg = LineConfigurator(p)
        cfg.replace_table(0, PowerTable(powers=[0] + [100] * 10))
        self.assertIs(p.carriers[0].table, original_special)
        self.assertEqual(p.carriers[0].table.power(1), 20)


class TestAdjacencyCoordinationTrap(unittest.TestCase):
    def test_d_zero_chain_needs_coordinated_move(self):
        # Three identical carriers, each with a cheap 0/1 table, D=0: every
        # connected chain must share one tier.  Starting all at 0, a single
        # carrier increment creates a difference of 1 and is rejected by the
        # greedy, whereas the exact solver raises the whole chain together.
        problem = ConfigProblem(
            [Carrier(frequency=i, table=PowerTable(powers=[0, 1])) for i in range(3)],
            total_power=10,
            max_level_diff=0,
        )
        exact = solve_exact(problem)
        report = greedy_run(problem)
        self.assertEqual(exact.levels, (1, 1, 1))
        self.assertEqual(exact.bits, 3)
        self.assertEqual(report.solution.levels, (0, 0, 0))
        self.assertEqual(report.n_steps, 0)
        assert_feasible(problem, exact)
        assert_feasible(problem, report.solution)

    def test_masked_chain_allows_independent_levels_under_d_zero(self):
        # Same D=0 setup but the middle carrier is masked and cuts the chain:
        # the two outer carriers are independent single-carrier chains.
        problem = ConfigProblem(
            [
                Carrier(frequency=0.0, table=PowerTable(powers=[0, 1])),
                Carrier(frequency=1.0, table=PowerTable(powers=[0, 1]), masked=True),
                Carrier(frequency=2.0, table=PowerTable(powers=[0, 1])),
            ],
            total_power=10,
            max_level_diff=0,
        )
        sol = solve_exact(problem)
        self.assertEqual(sol.levels, (1, 0, 1))
        self.assertEqual(sol.bits, 2)
        assert_feasible(problem, sol)


class TestGreedyAlwaysFeasible(unittest.TestCase):
    def test_greedy_output_satisfies_all_constraints_randomly(self):
        rng = random.Random(424242)
        for trial in range(120):
            p = random_problem(rng)
            report = greedy_run(p)
            assert_feasible(p, report.solution)
            # Every accepted step must itself be a legal single increment and
            # the reported final vector must equal the applied step sequence.
            levels = [0] * p.n
            for step in report.steps:
                self.assertEqual(levels[step.carrier], step.from_level)
                levels[step.carrier] = step.to_level
            self.assertEqual(tuple(levels), report.solution.levels)

    def test_greedy_gap_is_non_negative_on_random_instances(self):
        rng = random.Random(777)
        for trial in range(40):
            p = random_problem(rng)
            exact = solve_exact(p)
            greedy = greedy_run(p).solution
            assert_feasible(p, greedy)
            self.assertGreaterEqual(exact.bits, greedy.bits)


if __name__ == "__main__":
    unittest.main(verbosity=2)
