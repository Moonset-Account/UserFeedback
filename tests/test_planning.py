import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from elimplanner import (
    MAX_ELIMINABLE,
    Factor,
    FactorError,
    InfeasibleBudget,
    execute,
    min_degree_order,
    min_fill_order,
    plan,
)
from support import reference_table

DOM4 = {v: [0, 1] for v in "abcd"}


def random_instance(rng, scopes, density=0.8, lo=-2, hi=2):
    factors = {}
    for i, scope in enumerate(scopes):
        entries = {}
        for key in itertools.product(*[DOM4[v] for v in scope]):
            if rng.random() < density:
                choices = [x for x in range(lo, hi + 1) if x]
                entries[key] = rng.choice(choices)
        factors[f"f{i}"] = Factor(tuple(scope), entries)
    return factors


def random_instance_in(rng, dom, scopes, density=0.8, lo=-2, hi=2):
    factors = {}
    for i, scope in enumerate(scopes):
        entries = {}
        for key in itertools.product(*[dom[v] for v in scope]):
            if rng.random() < density:
                choices = [x for x in range(lo, hi + 1) if x]
                entries[key] = rng.choice(choices)
        factors[f"f{i}"] = Factor(tuple(scope), entries)
    return factors


def all_orders(variables):
    return list(itertools.permutations(variables))


class PlannerMatchesExhaustiveSearch(unittest.TestCase):
    def check_instance(self, factors, query):
        dom = DOM4
        free = [v for v in dom if v not in query]
        best_cost = None
        best_peak = None
        best_key = None
        for order in all_orders(free):
            rep = execute(dom, factors, query, order)
            if best_cost is None or rep.total_cost < best_cost:
                best_cost = rep.total_cost
            if best_peak is None or rep.peak_rows < best_peak:
                best_peak = rep.peak_rows
            key = (rep.total_cost, rep.peak_rows)
            if best_key is None or key < best_key:
                best_key = key
        p = plan(dom, factors, query)
        # Cost is minimised first, peak second.
        self.assertEqual((p.total_cost, p.peak_rows), best_key)
        self.assertEqual(p.total_cost, best_cost)
        # The chosen order must reproduce the plan's own reported numbers.
        replay = execute(dom, factors, query, p.order)
        self.assertEqual(replay.total_cost, p.total_cost)
        self.assertEqual(replay.peak_rows, p.peak_rows)
        self.assertEqual(dict(replay.final_entries), dict(p.final_entries))
        # And the values must agree with an independent dense enumeration.
        self.assertEqual(dict(p.final_entries), reference_table(dom, factors, query))
        # The minimum achievable peak is exposed through the budget path.
        budget_plan = plan(dom, factors, query, peak_budget=best_peak)
        self.assertEqual(budget_plan.peak_rows, best_peak)

    def test_chain_instances(self):
        rng = random.Random(2024)
        scopes = [("a", "b"), ("b", "c"), ("c", "d")]
        queries = [[], ["a"], ["d"], ["a", "d"], ["b"]]
        for _ in range(40):
            fs = random_instance(rng, scopes)
            for q in queries:
                self.check_instance(fs, q)

    def test_shared_variable_instances(self):
        rng = random.Random(99)
        scopes = [("a", "b"), ("a", "c"), ("b", "c"), ("c", "d")]
        for _ in range(25):
            fs = random_instance(rng, scopes, density=0.7)
            for q in ([], ["a"], ["b"], ["a", "d"]):
                self.check_instance(fs, q)

    def test_sparse_instances(self):
        rng = random.Random(7)
        scopes = [("a", "b"), ("b", "c"), ("c", "d")]
        for _ in range(30):
            fs = random_instance(rng, scopes, density=0.35, lo=-1, hi=1)
            for q in ([], ["a"], ["d"], ["a", "d"]):
                self.check_instance(fs, q)


class BudgetTests(unittest.TestCase):
    def test_budget_limits_and_optimality_within_budget(self):
        rng = random.Random(5)
        scopes = [("a", "b"), ("b", "c"), ("c", "d")]
        query = ["a", "d"]
        checked = 0
        for _ in range(30):
            fs = random_instance(rng, scopes)
            feasible = []
            for order in all_orders(["b", "c"]):
                rep = execute(DOM4, fs, query, order)
                feasible.append((rep.peak_rows, rep.total_cost, order))
            smallest = min(peak for peak, _, _ in feasible)
            largest = max(peak for peak, _, _ in feasible)
            for budget in range(smallest, largest + 1):
                p = plan(DOM4, fs, query, peak_budget=budget)
                self.assertLessEqual(p.peak_rows, budget)
                expected = min(
                    (cost, peak) for peak, cost, _ in feasible if peak <= budget
                )
                self.assertEqual((p.total_cost, p.peak_rows), expected)
                checked += 1
            # A budget below the smallest achievable peak is infeasible.
            if smallest > 0:
                with self.assertRaises(InfeasibleBudget):
                    plan(DOM4, fs, query, peak_budget=smallest - 1)
        self.assertGreater(checked, 0)

    def test_unconstrained_plan_is_cost_optimal(self):
        rng = random.Random(13)
        scopes = [("a", "b"), ("b", "c"), ("c", "d")]
        for _ in range(20):
            fs = random_instance(rng, scopes)
            expected = min(
                (rep.total_cost, rep.peak_rows)
                for order in all_orders(["b", "c"])
                for rep in [execute(DOM4, fs, ["a", "d"], order)]
            )
            p = plan(DOM4, fs, ["a", "d"])
            self.assertEqual((p.total_cost, p.peak_rows), expected)

    def test_budget_does_not_change_answer_when_generous(self):
        fs = {
            "ab": Factor(("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}),
            "bd": Factor(("b", "d"), {(0, 0): 1, (1, 1): 1}),
        }
        free = plan(DOM4, fs, ["a"], peak_budget=None)
        big = plan(DOM4, fs, ["a"], peak_budget=10_000)
        self.assertEqual(free.order, big.order)
        self.assertEqual(free.total_cost, big.total_cost)
        self.assertEqual(big.budget, 10_000)

    def test_invalid_budget_values(self):
        fs = {"ab": Factor(("a", "b"), {(0, 0): 1})}
        for bad in (-1, True, 1.5, "8"):
            with self.assertRaises(FactorError):
                plan(DOM4, fs, ["a"], peak_budget=bad)


class StepAccountingTests(unittest.TestCase):
    def test_peak_formula_and_total_cost(self):
        fs = {
            "ab": Factor(("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}),
            "bc": Factor(("b", "c"), {(0, 0): 1, (0, 1): 1, (1, 0): 1, (1, 1): -1}),
            "cd": Factor(("c", "d"), {(0, 0): 1, (0, 1): -1, (1, 0): 1, (1, 1): 1}),
        }
        rep = execute(DOM4, fs, ["a", "d"], ["b", "c"])
        self.assertEqual(len(rep.steps), 2)
        for step in rep.steps:
            self.assertEqual(
                step.peak_rows, sum(step.input_rows) + step.result_rows + 1
            )
        self.assertEqual(rep.peak_rows, max(s.peak_rows for s in rep.steps))
        self.assertEqual(rep.total_cost, sum(s.joined_rows for s in rep.steps))
        self.assertEqual(rep.steps[0].peak_rows, 13)
        self.assertEqual(rep.steps[1].peak_rows, 13)

    def test_single_input_step_counts_its_rows(self):
        # A table with one variable is summed out without a second operand;
        # its rows still traverse the product stream, so they are counted.
        f = Factor(("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3})
        rep = execute(DOM4, [f], ["a"], ["b"])
        step = rep.steps[0]
        self.assertEqual(step.input_rows, (3,))
        self.assertEqual(step.joined_rows, 3)
        self.assertEqual(step.result_rows, 2)
        self.assertEqual(step.peak_rows, 3 + 2 + 1)
        self.assertEqual(rep.total_cost, 3)

    def test_input_rows_are_current_tables(self):
        fs = {
            "ab": Factor(("a", "b"), {(0, 0): 1, (1, 1): 2}),
            "bc": Factor(("b", "c"), {(0, 1): 3}),
        }
        rep = execute(DOM4, fs, ["a"], ["b", "c"])
        first, second = rep.steps
        # Only b=0 matches the single row of bc, so the product stream has
        # one non-zero combination even though ab has two rows.
        self.assertEqual(first.input_rows, (2, 1))
        self.assertEqual(first.joined_rows, 1)
        self.assertEqual(first.result_rows, 1)
        self.assertEqual(second.input_rows, (1,))
        self.assertEqual(second.result_rows, 1)
        self.assertEqual(rep.final_entries, {(0,): 3})


class LimitTests(unittest.TestCase):
    def chain_factors(self, variables):
        return {
            f"f{i}": Factor(
                (variables[i], variables[i + 1]),
                {(0, 0): 1, (1, 1): 1},
            )
            for i in range(len(variables) - 1)
        }

    def test_eight_eliminable_variables_supported(self):
        variables = list("abcdefghi")
        dom = {v: [0, 1] for v in variables}
        fs = self.chain_factors(variables)
        p = plan(dom, fs, ["a"])
        self.assertEqual(len(p.order), MAX_ELIMINABLE)
        self.assertEqual(p.final_scope, ("a",))
        self.assertEqual(dict(p.final_entries), {(0,): 1, (1,): 1})

    def test_nine_eliminable_variables_rejected(self):
        variables = list("abcdefghij")
        dom = {v: [0, 1] for v in variables}
        fs = self.chain_factors(variables)
        with self.assertRaises(FactorError) as ctx:
            plan(dom, fs, ["a"])
        self.assertIn("maximum", str(ctx.exception))

    def test_eight_variables_plan_matches_exhaustive_search(self):
        variables = list("abcdefghi")  # query keeps i, eight are eliminable
        dom = {v: [0, 1] for v in variables}
        fs = self.chain_factors(variables)
        free = [v for v in variables if v != "i"]
        best = min(
            (rep.total_cost, rep.peak_rows)
            for order in itertools.permutations(free)
            for rep in [execute(dom, fs, ["i"], order)]
        )
        p = plan(dom, fs, ["i"])
        self.assertEqual((p.total_cost, p.peak_rows), best)
        self.assertEqual(dict(p.final_entries), {(0,): 1, (1,): 1})

    def test_eight_variables_with_cancellation(self):
        # Three-variable factors force every pair to share at least one
        # variable; the plan must still match brute force over 8! orders.
        rng = random.Random(77)
        variables = list("abcdefghi")
        dom = {v: [0, 1] for v in variables}
        scopes = [
            ("a", "b", "c"),
            ("c", "d", "e"),
            ("e", "f", "g"),
            ("g", "h", "i"),
            ("a", "d", "g"),
            ("b", "e", "h"),
            ("c", "f", "i"),
        ]
        fs = random_instance_in(rng, dom, scopes, density=0.55, lo=-1, hi=1)
        free = [v for v in variables if v != "i"]
        best = min(
            (rep.total_cost, rep.peak_rows)
            for order in itertools.permutations(free)
            for rep in [execute(dom, fs, ["i"], order)]
        )
        p = plan(dom, fs, ["i"])
        self.assertEqual((p.total_cost, p.peak_rows), best)
        self.assertEqual(dict(p.final_entries), reference_table(dom, fs, ["i"]))


class CounterexampleTests(unittest.TestCase):
    """Negative-coefficient cancellation defeats count-only order selection.

    Chain a-b-c-d, query keeps a and d.  Eliminating b first produces four
    non-zero rows over (a, c); eliminating c first cancels two rows of the
    (b, d) intermediate --- the count-only heuristics cannot see that because
    both candidate orders merge two tables into a two-variable scope.
    """

    def setUp(self):
        self.factors = {
            "ab": Factor(
                ("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}
            ),
            "bc": Factor(
                ("b", "c"), {(0, 0): 1, (0, 1): 1, (1, 0): 1, (1, 1): -1}
            ),
            "cd": Factor(
                ("c", "d"), {(0, 0): 1, (0, 1): -1, (1, 0): 1, (1, 1): 1}
            ),
        }
        self.query = ["a", "d"]

    def test_heuristics_pick_the_worse_order(self):
        self.assertEqual(min_fill_order(DOM4, self.factors, self.query), ("b", "c"))
        self.assertEqual(min_degree_order(DOM4, self.factors, self.query), ("b", "c"))

    def test_heuristic_exceeds_budget_while_planner_fits(self):
        heuristic = execute(
            DOM4,
            self.factors,
            self.query,
            min_fill_order(DOM4, self.factors, self.query),
        )
        # Count-only selection costs 16 combinations and peaks at 13 rows.
        self.assertEqual(heuristic.total_cost, 16)
        self.assertEqual(heuristic.peak_rows, 13)

        p = plan(DOM4, self.factors, self.query, peak_budget=12)
        self.assertEqual(p.order, ("c", "b"))
        self.assertEqual(p.total_cost, 12)
        self.assertEqual(p.peak_rows, 11)

        with self.assertRaises(InfeasibleBudget):
            plan(DOM4, self.factors, self.query, peak_budget=10)

    def test_cancellation_produces_smaller_intermediate(self):
        order_c_first = execute(DOM4, self.factors, self.query, ("c", "b"))
        self.assertEqual(order_c_first.steps[0].result_rows, 2)
        order_b_first = execute(DOM4, self.factors, self.query, ("b", "c"))
        self.assertEqual(order_b_first.steps[0].result_rows, 4)
        # Both orders nonetheless agree on the final answer.
        self.assertEqual(
            dict(order_c_first.final_entries), dict(order_b_first.final_entries)
        )
        self.assertEqual(
            dict(order_c_first.final_entries),
            reference_table(DOM4, list(self.factors.values()), self.query),
        )


if __name__ == "__main__":
    unittest.main()
