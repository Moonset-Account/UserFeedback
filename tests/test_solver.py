"""Unit tests for the dependency-free integer solver."""

import unittest

from evidence_recon.solver import (
    Constraint, SolverLimit, ceil_div, floor_div, is_feasible, normalize,
    optimize, propagate, reduce_symmetry, restrict, solve, value_range,
)


class ArithmeticTests(unittest.TestCase):
    def test_ceil_div_positive_denominator(self):
        self.assertEqual(ceil_div(7, 2), 4)
        self.assertEqual(ceil_div(-7, 2), -3)
        self.assertEqual(ceil_div(0, 5), 0)

    def test_ceil_div_negative_denominator(self):
        self.assertEqual(ceil_div(7, -2), -3)
        self.assertEqual(ceil_div(-7, -2), 4)

    def test_floor_div_matches_python(self):
        for a in range(-10, 11):
            for b in (-3, -2, 1, 2, 3):
                self.assertEqual(floor_div(a, b), a // b)


class SegmentTests(unittest.TestCase):
    def test_normalize_merges_touching(self):
        self.assertEqual(normalize([(0, 2), (3, 5)]), ((0, 5),))

    def test_normalize_keeps_gap(self):
        self.assertEqual(normalize([(0, 2), (4, 5)]), ((0, 2), (4, 5)))

    def test_restrict(self):
        self.assertEqual(restrict(((0, 10),), 3, 5), ((3, 5),))


class SolverTests(unittest.TestCase):
    def test_simple_equality(self):
        dom = {"x": ((0, 10),), "y": ((0, 10),)}
        cons = [Constraint((("x", 1), ("y", 1)), 7, 7)]
        sol = solve(dom, cons)
        self.assertIsNotNone(sol)
        self.assertEqual(sol["x"] + sol["y"], 7)

    def test_infeasible(self):
        dom = {"x": ((0, 3),)}
        cons = [Constraint((("x", 1),), 5, 6)]
        self.assertFalse(is_feasible(dom, cons))

    def test_non_convex_domain(self):
        dom = {"x": ((-1, 1), (8, 12))}
        cons = [Constraint((("x", 1),), 5, 5)]
        self.assertFalse(is_feasible(dom, cons))
        cons2 = [Constraint((("x", 1),), 9, 9)]
        self.assertTrue(is_feasible(dom, cons2))

    def test_value_range(self):
        dom = {"x": ((0, 10),), "y": ((0, 10),)}
        cons = [Constraint((("x", 1), ("y", 1)), 7, 7)]
        self.assertEqual(value_range(dom, cons, {"x": 1}), (0, 7))

    def test_optimize_max(self):
        dom = {"x": ((0, 10),), "y": ((0, 10),)}
        cons = [Constraint((("x", 1), ("y", 1)), 4, 6)]
        self.assertEqual(optimize(dom, cons, {"x": 1}, maximize=True), 6)
        self.assertEqual(optimize(dom, cons, {"x": 1}, maximize=False), 0)

    def test_negative_coefficients(self):
        dom = {"x": ((0, 10),), "y": ((0, 10),)}
        cons = [Constraint((("x", 1), ("y", -1)), 3, 3)]
        rng = value_range(dom, cons, {"y": 1})
        self.assertEqual(rng, (0, 7))

    def test_symmetry_reduction_preserves_solutions(self):
        dom = {"a": ((0, 5),), "b": ((0, 5),), "c": ((0, 5),)}
        cons = [Constraint((("a", 1), ("b", 1), ("c", 1)), 6, 6)]
        red_dom, red_cons, _, groups = reduce_symmetry(dom, cons, None)
        self.assertIn("a", groups)
        self.assertEqual(len(groups["a"]), 3)
        # the reduced model is a single equation a_sum == 6
        self.assertTrue(is_feasible(red_dom, red_cons))

    def test_symmetry_reduction_not_applied_to_asymmetric(self):
        dom = {"a": ((0, 5),), "b": ((0, 5),)}
        cons = [Constraint((("a", 1), ("b", 1)), 6, 6),
                Constraint((("a", 1),), 0, 2)]
        _, _, _, groups = reduce_symmetry(dom, cons, None)
        self.assertEqual(groups, {})

    def test_node_limit_raises(self):
        dom = {"x": ((0, 10**6),)}
        cons = [Constraint((("x", 1),), 500_000, 10**6)]
        # feasible, but picking a value needs many splits without a limit only
        # if we forbid propagation from finishing; ensure the limit plumbing
        # works by giving an absurdly small budget.
        with self.assertRaises(SolverLimit):
            solve(dom, cons, node_limit=0)

    def test_conflicting_pair(self):
        dom = {"x": ((0, 100),), "y": ((0, 100),)}
        cons = [
            Constraint((("x", 1), ("y", 1)), 70, 70),
            Constraint((("y", 1),), 40, 40),
            Constraint((("x", 1), ("y", 1)), 100, 100),
        ]
        self.assertFalse(is_feasible(dom, cons))


if __name__ == "__main__":
    unittest.main()
