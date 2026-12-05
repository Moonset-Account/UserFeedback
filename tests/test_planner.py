"""Hand-computed minimax planner cases (exact Fraction expectations)."""

import unittest
from fractions import Fraction as F

from expr_eval import (
    InputSpec,
    LayerBranch,
    MinimaxPlanner,
    Verdict,
    add,
    input_ref,
)


def case_single_input():
    # x in [0,10], query x > 5.
    return InputSpec(
        "x", (0, 10),
        [LayerBranch((4, 6), cost=1), LayerBranch((6, 8), cost=2)],
    )


def case_cheap_safe_y():
    """y's every branch forces x+y <= 10 (false); x has a costly gamble."""
    x = InputSpec(
        "x", (0, 6),
        [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=50)],
    )
    y = InputSpec(
        "y", (0, 6),
        [LayerBranch((0, 4), cost=1), LayerBranch((1, 4), cost=3)],
    )
    return [x, y], add(input_ref("x"), input_ref("y"))


def case_adaptive_nested():
    """x has a nested second layer; adaptive policy switches to deeper x."""
    x = InputSpec(
        "x", (0, 6),
        [
            LayerBranch(
                (0, 5), cost=1,
                children=[
                    LayerBranch((0, 4), cost=100),
                    LayerBranch((4, 5), cost=1),
                ],
            )
        ],
    )
    y = InputSpec(
        "y", (0, 6),
        [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=1)],
    )
    return [x, y], add(input_ref("x"), input_ref("y"))


def case_tie():
    spec = InputSpec(
        "a", (0, 6),
        [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=2)],
    )
    other = InputSpec(
        "b", (0, 6),
        [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=2)],
    )
    return [spec, other], add(input_ref("a"), input_ref("b"))


class TestPlannerBoundary(unittest.TestCase):
    def test_threshold_equal_upper_needs_no_read(self):
        planner = MinimaxPlanner([case_single_input()])
        plan = planner.plan(input_ref("x"), 10)  # upper endpoint == threshold
        self.assertIs(plan.verdict, Verdict.FALSE)
        self.assertIsNone(plan.action)
        self.assertEqual(plan.worst_case_cost, F(0))
        self.assertEqual(plan.actions, ())

    def test_constant_query_decided(self):
        planner = MinimaxPlanner([])  # no inputs needed for constants
        from expr_eval import Const

        plan = planner.plan(Const(3), 3)
        self.assertIs(plan.verdict, Verdict.FALSE)
        self.assertIsNone(plan.action)


class TestPlannerSingleInput(unittest.TestCase):
    def setUp(self):
        self.planner = MinimaxPlanner([case_single_input()])
        self.expr = input_ref("x")

    def test_root_scores_and_choice(self):
        plan = self.planner.plan(self.expr, 5)
        self.assertIs(plan.verdict, Verdict.UNKNOWN)
        self.assertEqual(plan.action, "x")
        self.assertEqual(plan.worst_case_cost, F(2))  # max(1, 2)
        score = plan.chosen
        self.assertEqual(score.input_id, "x")
        self.assertEqual(score.worst_case_cost, F(2))
        totals = [(b.index, b.cost, b.continuation_worst_cost, b.total_worst_cost)
                  for b in score.branches]
        self.assertEqual(totals, [(0, F(1), F(0), F(1)), (1, F(2), F(0), F(2))])

    def test_adversarial_branch_picks_costlier_total(self):
        index = self.planner.best_branch_index(self.expr, 5, {}, "x")
        self.assertEqual(index, 1)


class TestPlannerMinimaxChoice(unittest.TestCase):
    def test_chooses_cheap_safe_input(self):
        specs, expr = case_cheap_safe_y()
        plan = MinimaxPlanner(specs).plan(expr, 10)
        # y action worst = max(1, 3) = 3 and every y branch decides false.
        # x action worst = max(1, 50 + max(1,3)) = 53.
        self.assertEqual(plan.action, "y")
        self.assertEqual(plan.worst_case_cost, F(3))
        by_id = {a.input_id: a for a in plan.actions}
        self.assertEqual(by_id["y"].worst_case_cost, F(3))
        self.assertEqual([b.total_worst_cost for b in by_id["y"].branches], [F(1), F(3)])
        self.assertEqual(by_id["x"].worst_case_cost, F(53))
        self.assertEqual([b.total_worst_cost for b in by_id["x"].branches], [F(1), F(53)])
        # ranking order
        self.assertEqual([a.input_id for a in plan.actions], ["y", "x"])

    def test_tie_breaks_lexicographically(self):
        specs, expr = case_tie()
        plan = MinimaxPlanner(specs).plan(expr, 10)
        self.assertEqual(plan.action, "a")
        self.assertEqual(plan.worst_case_cost, F(4))
        self.assertEqual([a.input_id for a in plan.actions], ["a", "b"])


class TestPlannerAdaptiveNesting(unittest.TestCase):
    def setUp(self):
        specs, self.expr = case_adaptive_nested()
        self.planner = MinimaxPlanner(specs)

    def test_root_prefers_nested_x(self):
        plan = self.planner.plan(self.expr, 10)
        # Hand-derived values: x root score 101, y root score 102 -> choose x.
        self.assertEqual(plan.action, "x")
        self.assertEqual(plan.worst_case_cost, F(101))
        by_id = {a.input_id: a for a in plan.actions}
        self.assertEqual(by_id["x"].worst_case_cost, F(101))
        self.assertEqual(by_id["y"].worst_case_cost, F(102))

    def test_after_first_x_branch_planner_switches_to_deeper_x(self):
        # State after revealing x0 = LayerBranch((0,5), cost 1).
        plan = self.planner.plan(self.expr, 10, {"x": (0,)})
        self.assertEqual(plan.action, "x")
        self.assertEqual(plan.worst_case_cost, F(100))
        x_score = next(a for a in plan.actions if a.input_id == "x")
        self.assertEqual(
            [(b.index, b.total_worst_cost) for b in x_score.branches],
            [(0, F(100)), (1, F(2))],
        )
        y_score = next(a for a in plan.actions if a.input_id == "y")
        self.assertEqual(y_score.worst_case_cost, F(101))

    def test_deep_leaf_state_falls_back_to_y(self):
        # x revealed down to x01 = [4,5] (leaf child); only y remains.
        plan = self.planner.plan(self.expr, 10, {"x": (0, 1)})
        self.assertEqual(plan.action, "y")
        self.assertEqual(plan.worst_case_cost, F(1))

    def test_exhausted_straddling_state_has_no_action(self):
        # Both inputs at leaf paths whose intervals still cross t=10.
        plan = self.planner.plan(self.expr, 10, {"x": (0, 1), "y": (1,)})
        self.assertIs(plan.action, None)
        self.assertIs(plan.verdict, Verdict.UNKNOWN)
        self.assertEqual(plan.worst_case_cost, F(0))


class TestPlannerValidation(unittest.TestCase):
    def test_non_narrowing_branch_rejected(self):
        bad = InputSpec("z", (0, 10), [LayerBranch((0, 10), cost=1)])
        with self.assertRaises(ValueError):
            MinimaxPlanner([bad])

    def test_equal_nested_child_rejected(self):
        bad = InputSpec(
            "z", (0, 10),
            [LayerBranch((1, 9), cost=1, children=[LayerBranch((1, 9), cost=1)])],
        )
        with self.assertRaises(ValueError):
            MinimaxPlanner([bad])

    def test_out_of_containment_rejected(self):
        bad = InputSpec("z", (0, 10), [LayerBranch((-1, 9), cost=1)])
        with self.assertRaises(ValueError):
            MinimaxPlanner([bad])

    def test_unknown_input_in_expression(self):
        planner = MinimaxPlanner([case_single_input()])
        with self.assertRaises(KeyError):
            planner.plan(input_ref("nope"), 5)


if __name__ == "__main__":
    unittest.main()
