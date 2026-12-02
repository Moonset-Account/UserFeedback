"""边界与交错情况：字符串顶点、零权边、大整数、坏输入等。"""

import unittest

from batchsp import (
    Edge,
    Engine,
    Graph,
    PartitionMap,
    solve,
    FINITE,
    UNBOUNDED,
    UNREACHABLE,
)
from helpers import assert_matches_reference, assert_solution_valid


class TestEdgeCases(unittest.TestCase):
    def test_string_vertex_ids(self):
        g = Graph(
            ["s", "a", "b"],
            [
                Edge("sa", "s", "a", -3),
                Edge("ab", "a", "b", 5),
                Edge("bs", "b", "s", -1),
            ],
        )
        pm = PartitionMap({"s": 0, "a": 0, "b": 1})
        sol = solve(g, pm, "s")
        assert_solution_valid(g, "s", sol)
        assert_matches_reference(g, "s", sol)
        self.assertEqual(sol.result_of("a").distance, -3)
        self.assertEqual(sol.result_of("b").distance, 2)

    def test_zero_weight_edges_and_paths(self):
        g = Graph(
            [0, 1, 2],
            [Edge("a", 0, 1, 0), Edge("b", 1, 2, 0), Edge("c", 0, 2, 0)],
        )
        pm = PartitionMap.balanced(g.vertices, 2)
        sol = solve(g, pm, 0)
        for v in g.vertices:
            self.assertEqual(sol.result_of(v).kind, FINITE)
            self.assertEqual(sol.result_of(v).distance, 0)
        assert_solution_valid(g, 0, sol)

    def test_large_integer_weights(self):
        big = 10**30
        g = Graph(
            [0, 1, 2],
            [
                Edge("a", 0, 1, big),
                Edge("b", 1, 2, -big + 7),
            ],
        )
        pm = PartitionMap({0: "p", 1: "p", 2: "q"})
        sol = solve(g, pm, 0)
        self.assertEqual(sol.result_of(2).distance, 7)
        assert_solution_valid(g, 0, sol)

    def test_big_negative_cycle(self):
        big = 10**40
        g = Graph(
            [0, 1],
            [Edge("a", 0, 1, big), Edge("b", 1, 0, -big - 1)],
        )
        pm = PartitionMap.balanced(g.vertices, 2)
        sol = solve(g, pm, 0)
        self.assertEqual(sol.result_of(0).kind, UNBOUNDED)
        self.assertEqual(sol.result_of(1).kind, UNBOUNDED)
        w = sol.result_of(0).witness
        self.assertEqual(w.cycle_weight, -1)
        assert_solution_valid(g, 0, sol)

    def test_non_integer_weight_rejected(self):
        with self.assertRaises(TypeError):
            Graph([0, 1], [Edge("a", 0, 1, 1.5)])  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Graph([0, 1], [Edge("b", 0, 1, True)])  # type: ignore[arg-type]

    def test_duplicate_vertex_and_edge_ids_rejected(self):
        with self.assertRaises(ValueError):
            Graph([0, 0], [])
        with self.assertRaises(ValueError):
            Graph(
                [0, 1],
                [Edge("x", 0, 1, 1), Edge("x", 1, 0, 2)],
            )

    def test_unknown_endpoint_and_empty_graph_rejected(self):
        with self.assertRaises(KeyError):
            Graph([0], [Edge("a", 0, 9, 1)])
        with self.assertRaises(ValueError):
            Graph([], [])

    def test_step_after_halt_raises(self):
        g = Graph([0], [])
        eng = Engine(g, PartitionMap({0: 0}), 0)
        eng.run()
        self.assertTrue(eng.idle)
        with self.assertRaises(RuntimeError):
            eng.step()

    def test_alternating_improvements_interleave(self):
        # 两条支路交错改进同一顶点，验证多轮消息交错下取全局最小。
        # 0->1->... 慢链 vs 0->2 快链，最终 3 的距离由多轮最小值决定。
        g = Graph(
            [0, 1, 2, 3],
            [
                Edge("a", 0, 1, 100),
                Edge("b", 1, 3, 100),
                Edge("c", 0, 2, 1),
                Edge("d", 2, 3, 1),
                Edge("e", 2, 1, -150),  # 快链回头把 1 改成 -149
            ],
        )
        pm = PartitionMap.balanced(g.vertices, 2)
        sol = solve(g, pm, 0)
        assert_solution_valid(g, 0, sol)
        assert_matches_reference(g, 0, sol)
        self.assertEqual(sol.result_of(1).distance, -149)
        self.assertEqual(sol.result_of(3).distance, -49)

    def test_solution_snapshot_is_final_barrier(self):
        g = Graph(
            [0, 1], [Edge("a", 0, 1, -2)]
        )
        pm = PartitionMap({0: 0, 1: 1})
        sol = solve(g, pm, 0)
        snap = sol.snapshot
        self.assertEqual(snap.distances, {0: 0, 1: -2})
        self.assertEqual(snap.pending, ())
        self.assertTrue(snap.idle)

    def test_unreachable_component_with_positive_cycle(self):
        g = Graph(
            [0, 1, 2],
            [Edge("a", 1, 2, 1), Edge("b", 2, 1, 1)],
        )
        pm = PartitionMap.balanced(g.vertices, 1)
        sol = solve(g, pm, 0)
        self.assertEqual(sol.kinds(), {0: FINITE, 1: UNREACHABLE, 2: UNREACHABLE})


if __name__ == "__main__":
    unittest.main()
