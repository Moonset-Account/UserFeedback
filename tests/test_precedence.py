"""Tests for :func:`handwriting_order.optimal_precedence`."""

import unittest

import handwriting_order as hw


def crossing_problem(defer_cost, upper="A", orders=()):
    a = hw.Stroke("A", "w1", ("X",))
    b = hw.Stroke("B", "w2", ("X",))
    x = hw.Crossing("X", "A", "B", upper, defer_cost)
    return hw.Problem([a, b], [x], list(orders))


PASS_A = hw.Mark.passage("A", "X")
PASS_B = hw.Mark.passage("B", "X")


class AllAgreeTests(unittest.TestCase):
    def test_expensive_defer_all_agree_b_before_a(self):
        # Deferring costs 10, so every cheapest explanation trusts the
        # observation: A on top => B passes first. All agree B < A.
        problem = crossing_problem(10, upper="A")
        result = hw.optimal_precedence(problem, PASS_A, PASS_B)
        self.assertEqual(result.min_cost, 0)
        self.assertTrue(result.b_before_a)
        self.assertFalse(result.a_before_b)
        self.assertEqual(result.relation, "b_before_a")
        self.assertTrue(result.all_agree)

    def test_upper_is_b_flips_direction(self):
        problem = crossing_problem(10, upper="B")
        result = hw.optimal_precedence(problem, PASS_A, PASS_B)
        self.assertTrue(result.a_before_b)
        self.assertFalse(result.b_before_a)
        self.assertEqual(result.relation, "a_before_b")


class BothExplainableTests(unittest.TestCase):
    def test_free_defer_yields_both(self):
        # Deferring costs 0, so an explanation that suspends the observation
        # is also cheapest; without the claim the two passes are unconstrained
        # and both orders are realisable.
        problem = crossing_problem(0, upper="A")
        result = hw.optimal_precedence(problem, PASS_A, PASS_B)
        self.assertEqual(result.min_cost, 0)
        self.assertTrue(result.a_before_b)
        self.assertTrue(result.b_before_a)
        self.assertEqual(result.relation, "both")
        self.assertFalse(result.all_agree)

    def test_down_and_up_marks(self):
        # The down of A and the up of A: within one stroke, down always
        # precedes up, and every explanation agrees.
        problem = crossing_problem(10, upper="A")
        result = hw.optimal_precedence(
            problem, hw.Mark.down("A"), hw.Mark.up("A")
        )
        self.assertEqual(result.relation, "a_before_b")
        self.assertTrue(result.all_agree)

    def test_pass_against_down(self):
        # B on top => B passes second, so A passes first: A.down < A.pass <
        # B.pass. A.down therefore always precedes B.pass; all explanations
        # agree even though the ink claim only speaks about the passes.
        problem = crossing_problem(10, upper="B")
        result = hw.optimal_precedence(
            problem, hw.Mark.down("A"), hw.Mark.passage("B", "X")
        )
        self.assertTrue(result.a_before_b)
        self.assertFalse(result.b_before_a)
        self.assertEqual(result.relation, "a_before_b")

    def test_up_against_pass_can_go_either_way(self):
        # B on top => A passes first.  B.pass and A.up are unordered by the
        # claim (A.up may land before or after B's pass), so both are possible.
        problem = crossing_problem(10, upper="B")
        result = hw.optimal_precedence(
            problem, hw.Mark.passage("B", "X"), hw.Mark.up("A")
        )
        self.assertTrue(result.a_before_b)
        self.assertTrue(result.b_before_a)
        self.assertEqual(result.relation, "both")


class ValidationTests(unittest.TestCase):
    def test_unknown_stroke_rejected(self):
        problem = crossing_problem(10, upper="A")
        with self.assertRaises(ValueError):
            hw.optimal_precedence(
                problem, hw.Mark.down("Z"), PASS_A
            )

    def test_pass_crossing_not_on_stroke_rejected(self):
        problem = crossing_problem(10, upper="A")
        with self.assertRaises(ValueError):
            hw.optimal_precedence(
                problem, hw.Mark.passage("A", "Y"), PASS_B
            )

    def test_identical_marks_rejected(self):
        problem = crossing_problem(10, upper="A")
        with self.assertRaises(ValueError):
            hw.optimal_precedence(problem, PASS_A, PASS_A)

    def test_infeasible_propagates(self):
        orders = [
            hw.EventOrder("A", "up", "B", "down"),
            hw.EventOrder("B", "up", "A", "down"),
        ]
        a = hw.Stroke("A", "w1", ())
        b = hw.Stroke("B", "w2", ())
        problem = hw.Problem([a, b], [], orders)
        with self.assertRaises(hw.InfeasibleProblem):
            hw.optimal_precedence(
                problem, hw.Mark.down("A"), hw.Mark.up("B")
            )


if __name__ == "__main__":
    unittest.main()
