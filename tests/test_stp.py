"""Unit tests for the integer difference-constraint engine."""

import unittest

from forensic_ts.stp import DifferenceGraph, Edge


class TestDifferenceGraph(unittest.TestCase):
    def test_simple_order_feasible_and_witness(self):
        g = DifferenceGraph(["a", "b"])
        # a <= b  -> a - b <= 0 : add_diff(x=a, y=b, 0) => edge b->a w0
        g.add_diff("a", "b", 0)
        g.add_unary("a", 10, 20)
        g.add_unary("b", 0, 100)
        res = g.floyd_warshall()
        self.assertTrue(res.feasible)
        w = res.lower_tight_assignment()
        self.assertEqual(w["<ZERO>"], 0)
        self.assertGreaterEqual(w["b"], w["a"])
        self.assertTrue(10 <= w["a"] <= 20)
        self.assertTrue(0 <= w["b"] <= 100)

    def test_negative_cycle_detected(self):
        g = DifferenceGraph(["a", "b"])
        # a - b <= -5  (a at least 5 before b)
        g.add_diff("a", "b", -5)
        # b - a <= -10 (b at least 10 before a) -> cycle total -15
        g.add_diff("b", "a", -10)
        res = g.floyd_warshall()
        self.assertFalse(res.feasible)
        self.assertIsNotNone(res.negative_cycle)

    def test_unary_contradiction_is_negative_cycle(self):
        g = DifferenceGraph(["x"])
        # 0 <= x <= 10 plus Z - x <= -20 (i.e. x >= 20) -> contradiction.
        g.add_unary("x", 0, 10)
        g.add_diff("x", "<ZERO>", -20)
        res = g.floyd_warshall()
        self.assertFalse(res.feasible)

    def test_tight_bounds_reflect_constraints(self):
        g = DifferenceGraph(["a", "b"])
        g.add_unary("a", 0, 100)
        g.add_unary("b", 0, 100)
        g.add_diff("a", "b", 5)   # a - b <= 5
        res = g.floyd_warshall()
        self.assertTrue(res.feasible)
        la, ua = res.bounds(g.node("a"))
        lb, ub = res.bounds(g.node("b"))
        # a can reach 100 only if b >= 95; tight upper of a via b chain...
        self.assertEqual(la, 0)
        self.assertEqual(ub, 100)
        self.assertEqual(lb, 0)
        self.assertEqual(ub, 100)

    def test_lower_tight_witness_satisfies_every_edge(self):
        g = DifferenceGraph(["a", "b", "c"])
        g.add_unary("a", 0, 1000)
        g.add_unary("b", 0, 1000)
        g.add_unary("c", 0, 1000)
        g.add_diff("a", "b", 3)
        g.add_diff("b", "c", -2)
        g.add_diff("c", "a", 7)
        res = g.floyd_warshall()
        self.assertTrue(res.feasible)
        w = res.lower_tight_assignment()
        self.assertTrue(w["a"] - w["b"] <= 3)
        self.assertTrue(w["b"] - w["c"] <= -2)
        self.assertTrue(w["c"] - w["a"] <= 7)

    def test_feasible_with_extra_edges_binary_query(self):
        g = DifferenceGraph(["x"])
        g.add_unary("x", 0, 100)
        # Query x >= 60 via edge x -> Z weight -60.
        extra = [Edge(src=g.node("x"), dst=g.zero, weight=-60)]
        self.assertTrue(g.is_feasible(extra))
        extra_bad = [Edge(src=g.node("x"), dst=g.zero, weight=-150)]
        self.assertFalse(g.is_feasible(extra_bad))

    def test_feasible_without_predicate(self):
        g = DifferenceGraph(["a", "b"])
        e_order = g.add_diff("a", "b", 0)
        g.add_diff("b", "a", -1)  # contradictory with a<=b? a-b<=0 and b-a<=-1
        # Actually these are compatible (a<=b and b<=a-1 impossible? b-a<=-1 => b<a)
        # -> negative cycle; removing the order edge restores feasibility.
        self.assertFalse(g.is_feasible())
        self.assertTrue(g.feasible_without(lambda e: e is e_order))


if __name__ == "__main__":
    unittest.main()
