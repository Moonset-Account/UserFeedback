"""Coloring tests: exact chromatic number vs. brute force on small graphs."""

import random
import unittest

from desensitizer.coloring import (
    brute_force_chromatic,
    chromatic_number,
)


class TestColoring(unittest.TestCase):
    def test_empty_graph(self):
        k, coloring = chromatic_number([], [])
        self.assertEqual(k, 0)
        self.assertEqual(coloring, {})

    def test_single_node(self):
        k, coloring = chromatic_number(["a"], [])
        self.assertEqual(k, 1)
        self.assertEqual(coloring["a"], 0)

    def test_disjoint_nodes_share_one_color(self):
        k, coloring = chromatic_number(["a", "b", "c"], [])
        self.assertEqual(k, 1)
        self.assertEqual(len(set(coloring.values())), 1)

    def test_triangle_needs_three(self):
        edges = [("a", "b"), ("b", "c"), ("a", "c")]
        k, coloring = chromatic_number(["a", "b", "c"], edges)
        self.assertEqual(k, 3)
        self.assertEqual(len(set(coloring.values())), 3)

    def test_diamond_needs_two(self):
        # a connected to b and c; b and c not connected; d connected to both.
        # Non-adjacent pairs (b,c) and (a,d) share the two colors.
        edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]
        k, coloring = chromatic_number(["a", "b", "c", "d"], edges)
        self.assertEqual(k, 2)
        self.assertEqual(coloring["b"], coloring["c"])
        self.assertEqual(coloring["a"], coloring["d"])
        self.assertNotEqual(coloring["a"], coloring["b"])

    def test_4_clique_plus_isolated(self):
        nodes = ["a", "b", "c", "d", "z"]
        edges = [(x, y) for x in "abcd" for y in "abcd" if x < y]
        k, coloring = chromatic_number(nodes, edges)
        self.assertEqual(k, 4)
        # Isolated node reuses an existing color.
        self.assertIn(coloring["z"], {coloring[n] for n in "abcd"})

    def test_matches_brute_force_on_random_graphs(self):
        rng = random.Random(20261204)
        for trial in range(40):
            n = rng.randint(1, 6)
            nodes = [f"v{i}" for i in range(n)]
            edges = []
            for i in range(n):
                for j in range(i + 1, n):
                    if rng.random() < 0.4:
                        edges.append((nodes[i], nodes[j]))
            exact, coloring = chromatic_number(nodes, edges)
            brute = brute_force_chromatic(nodes, edges)
            self.assertEqual(exact, brute, f"trial {trial}: {nodes} {edges}")
            # And the returned coloring is valid.
            for a, b in edges:
                self.assertNotEqual(coloring[a], coloring[b])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
