"""Boundary decision rules, AST construction and interval propagation."""

import unittest
from fractions import Fraction

from expr_eval import (
    Add,
    Const,
    InputRef,
    Min,
    Verdict,
    add,
    collect_input_ids,
    decide,
    gt,
    input_ref,
    min_expr,
    propagate,
)
from expr_eval.intervals import Interval


class TestStrictThresholdBoundary(unittest.TestCase):
    """The prompt's highlighted rule: threshold == closed upper -> false."""

    def test_threshold_equal_upper_is_false(self):
        self.assertIs(decide(Interval(1, 5), 5), Verdict.FALSE)
        self.assertIs(decide(Interval("1/3", "2/3"), "2/3"), Verdict.FALSE)

    def test_threshold_equal_degenerate_point_is_false(self):
        self.assertIs(decide(Interval.point(5), 5), Verdict.FALSE)

    def test_threshold_equal_lower_still_unknown(self):
        # Strict >: the lower endpoint equals t and is a valid value.
        self.assertIs(decide(Interval(0, 10), 0), Verdict.UNKNOWN)
        self.assertIs(decide(Interval("1/2", 1), "1/2"), Verdict.UNKNOWN)

    def test_strictly_above_is_true(self):
        self.assertIs(decide(Interval(6, 10), 5), Verdict.TRUE)
        self.assertIs(decide(Interval("1/2", "3/4"), "1/3"), Verdict.TRUE)
        # lo > t even when lo is only infinitesimally above (exact rationals)
        self.assertIs(decide(Interval(Fraction(1, 3), 1), Fraction(1, 3) - Fraction(1, 10**9)),
                      Verdict.TRUE)

    def test_straddling_is_unknown(self):
        self.assertIs(decide(Interval(0, 10), 5), Verdict.UNKNOWN)
        self.assertIs(decide(Interval("1/3", "2/3"), "1/2"), Verdict.UNKNOWN)

    def test_threshold_above_upper_is_false(self):
        self.assertIs(decide(Interval(0, 4), 5), Verdict.FALSE)


class TestAstAndPropagation(unittest.TestCase):
    def test_builders_and_plus_operator(self):
        node = add(input_ref("x"), 1, Const(2))
        self.assertIsInstance(node, Add)
        self.assertEqual(collect_input_ids(node), ("x",))
        # operator sugar
        node2 = input_ref("x") + Fraction(2)
        self.assertIsInstance(node2, Add)
        self.assertEqual(propagate(node2, {"x": Interval(1, 3)}), Interval(3, 5))

    def test_min_nary(self):
        node = min_expr(input_ref("x"), input_ref("y"), 0)
        self.assertIsInstance(node, Min)
        iv = propagate(node, {"x": Interval(1, 4), "y": Interval(3, 8)})
        # min(x,y,0): range [min(1,3,0), min(4,8,0)] = [0, 0]
        self.assertEqual(iv, Interval.point(0))

    def test_add_and_min_interval_values(self):
        expr = add(input_ref("x"), min_expr(input_ref("y"), input_ref("z")))
        intervals = {"x": Interval(1, 2), "y": Interval(3, 4), "z": Interval(2, 5)}
        # min(y,z) in [min(3,2), min(4,5)] = [2, 4]
        # x + min(...) in [1+2, 2+4] = [3, 6]
        self.assertEqual(propagate(expr, intervals), Interval(3, 6))

    def test_shared_input_used_everywhere(self):
        # The same input id appears twice; one interval lookup drives both.
        expr = add(input_ref("x"), min_expr(input_ref("x"), Const(0)))
        iv = propagate(expr, {"x": Interval(-2, 5)})
        # min(x, 0) in [min(-2,0), min(5,0)] = [-2, 0]
        # x + min(x,0): naive interval propagation gives [-2 + -2, 5 + 0] = [-4, 5]
        self.assertEqual(iv, Interval(-4, 5))
        self.assertEqual(collect_input_ids(expr), ("x",))

    def test_query_node_carries_threshold(self):
        query = gt(input_ref("x"), "1/2")
        self.assertEqual(query.threshold, Fraction(1, 2))
        self.assertIsInstance(query.expr, InputRef)
        self.assertEqual(collect_input_ids(query), ("x",))

    def test_constant_expression_equality_boundary(self):
        # 1 + 2 = 3 exactly; strict > 3 is false at the closed point.
        expr = add(Const(1), Const(2))
        self.assertEqual(propagate(expr, {}), Interval.point(3))
        self.assertIs(decide(propagate(expr, {}), 3), Verdict.FALSE)
        self.assertIs(decide(propagate(expr, {}), 2), Verdict.TRUE)

    def test_unknown_input_raises(self):
        with self.assertRaises(KeyError):
            propagate(input_ref("ghost"), {})


if __name__ == "__main__":
    unittest.main()
