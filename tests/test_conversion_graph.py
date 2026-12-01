"""Tests for the weighted conversion graph and numbered path tie-break."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import Array, ConversionGraph, Scalar, Var
from type_resolver.errors import GraphError

I, F, T, B = Scalar("int"), Scalar("float"), Scalar("text"), Scalar("bool")


class TestConversionGraph(unittest.TestCase):
    def test_identity_path(self):
        g = ConversionGraph([(I, F, 1)])
        path = g.shortest_path(I, I)
        self.assertIsNotNone(path)
        self.assertTrue(path.is_identity)
        self.assertEqual(path.cost, 0)
        self.assertEqual(path.numbers, ())

    def test_direct_edge_auto_number_and_cost(self):
        g = ConversionGraph([(I, F, 1)])
        path = g.shortest_path(I, F)
        self.assertEqual(path.cost, 1)
        self.assertEqual(path.numbers, (1,))
        self.assertEqual([e.number for e in path.edges], [1])
        self.assertEqual(g.min_cost(I, F), 1)

    def test_multi_edge_path_sums_cost_and_numbers(self):
        g = ConversionGraph([(I, F, 2), (F, T, 3)])
        path = g.shortest_path(I, T)
        self.assertEqual(path.cost, 5)
        self.assertEqual(path.numbers, (1, 2))
        self.assertIn("#1(2)", path.render())
        self.assertIn("#2(3)", path.render())

    def test_unreachable_returns_none(self):
        g = ConversionGraph([(I, F, 1)])
        self.assertIsNone(g.shortest_path(T, I))
        self.assertIsNone(g.min_cost(T, I))
        self.assertFalse(g.has_path(T, I))
        self.assertEqual(g.all_min_cost_paths(T, I), ())

    def test_equal_cost_paths_tie_broken_by_declared_numbers(self):
        # Three equivalent int -> text routes, all cost 5.
        g = ConversionGraph([
            (I, F, 2), (F, T, 3),   # route A numbers (1, 2)
            (I, B, 2), (B, T, 3),   # route B numbers (3, 4)
            (I, T, 5),              # direct  route C number (5,)
        ])
        all_paths = g.all_min_cost_paths(I, T)
        self.assertEqual([p.numbers for p in all_paths], [(1, 2), (3, 4), (5,)])

        chosen = g.shortest_path(I, T)
        self.assertEqual(chosen.cost, 5)
        self.assertEqual(chosen.numbers, (1, 2))  # lexicographically smallest

    def test_explicit_numbers_drive_tie_break(self):
        g = ConversionGraph([
            (I, F, 2, 7), (F, T, 3, 8),   # (7, 8)
            (I, B, 2, 1), (B, T, 3, 2),   # (1, 2) wins
            (I, T, 5, 9),                 # (9,)
        ])
        chosen = g.shortest_path(I, T)
        self.assertEqual(chosen.numbers, (1, 2))
        self.assertEqual(chosen.cost, 5)

    def test_lower_cost_beats_small_numbers(self):
        g = ConversionGraph([
            (I, F, 10, 1), (F, T, 100, 2),   # expensive but low numbers
            (I, B, 1, 3), (B, T, 1, 4),      # cheap route numbers (3, 4)
        ])
        chosen = g.shortest_path(I, T)
        self.assertEqual(chosen.cost, 2)
        self.assertEqual(chosen.numbers, (3, 4))

    def test_array_type_edges_supported(self):
        ai, af = Array(I), Array(F)
        g = ConversionGraph([(I, F, 1), (ai, af, 2)])
        path = g.shortest_path(ai, af)
        self.assertEqual(path.cost, 2)
        self.assertEqual(path.numbers, (2,))

    def test_string_endpoints(self):
        g = ConversionGraph.from_rules([("int", "float", 1)])
        path = g.shortest_path("int", "float")
        self.assertEqual(path.src, I)
        self.assertEqual(path.dst, F)
        self.assertEqual(path.cost, 1)

    def test_cycle_and_zero_cost(self):
        # A cycle with a zero-cost edge must not break path finding.
        g = ConversionGraph([(I, F, 0), (F, I, 0), (F, T, 4)])
        path = g.shortest_path(I, T)
        self.assertEqual(path.cost, 4)
        # Composite tie-break returns a simple sensible route.
        self.assertEqual(path.numbers, (1, 3))

    def test_duplicate_number_rejected(self):
        with self.assertRaises(GraphError):
            ConversionGraph([(I, F, 1, 1), (F, T, 2, 1)])

    def test_negative_cost_rejected(self):
        with self.assertRaises(GraphError):
            ConversionGraph([(I, F, -1)])

    def test_variable_endpoint_rejected(self):
        with self.assertRaises(GraphError):
            ConversionGraph([(Var("T"), I, 1)])

    def test_bad_edge_tuple(self):
        with self.assertRaises(GraphError):
            ConversionGraph([(I, F, 1, 2, 3)])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
