"""正常场景：正权/混合权图上的有限代价、最短路与不可达分类。"""

import unittest

from batchsp import (
    DefaultArrivalPolicy,
    Edge,
    Engine,
    Graph,
    PartitionMap,
    ScriptedArrivalPolicy,
    solve,
    FINITE,
    UNREACHABLE,
)
from helpers import assert_matches_reference, assert_solution_valid, path_weight


def diamond_graph():
    # 0 ->1(5)->2(-2)->3(1)；0->2(6)；1->3(4)；4 孤立；4->5
    g = Graph(
        [0, 1, 2, 3, 4, 5],
        [
            Edge("a", 0, 1, 5),
            Edge("b", 0, 2, 6),
            Edge("c", 1, 2, -2),
            Edge("d", 2, 3, 1),
            Edge("e", 1, 3, 4),
            Edge("f", 4, 5, 1),
        ],
    )
    return g


class TestBasicShortestPath(unittest.TestCase):
    def setUp(self):
        self.graph = diamond_graph()
        self.pm = PartitionMap.balanced(self.graph.vertices, 3)

    def test_distances_and_paths(self):
        sol = solve(self.graph, self.pm, 0)
        assert_solution_valid(self.graph, 0, sol)
        expected = {0: 0, 1: 5, 2: 3, 3: 4}
        self.assertEqual(sol.finite_distances(), expected)

        r3 = sol.result_of(3)
        self.assertEqual(r3.path_vertices, (0, 1, 2, 3))
        self.assertEqual(r3.path_edges, ("a", "c", "d"))
        self.assertEqual(
            path_weight(self.graph, r3.path_vertices, r3.path_edges), 4
        )

    def test_unreachable_vertices(self):
        sol = solve(self.graph, self.pm, 0)
        self.assertEqual(sol.result_of(4).kind, UNREACHABLE)
        self.assertEqual(sol.result_of(5).kind, UNREACHABLE)

    def test_source_self_path(self):
        sol = solve(self.graph, self.pm, 0)
        r0 = sol.result_of(0)
        self.assertEqual(r0.kind, FINITE)
        self.assertEqual(r0.distance, 0)
        self.assertEqual(r0.path_vertices, (0,))
        self.assertEqual(r0.path_edges, ())

    def test_superstep_progression_and_halt(self):
        eng = Engine(self.graph, self.pm, 0)
        snap = eng.run()
        # 超步 0..n，共 n+1 轮；无负环时引擎应因空闲提前停机。
        self.assertTrue(eng.idle)
        self.assertLessEqual(eng.superstep, len(self.graph) + 1)
        self.assertEqual(snap.superstep, eng.superstep)
        # 第一轮只有源点被更新。
        self.assertEqual(eng.history[0]["updated"], {0: 0})
        # 每轮发出的消息都指向下一轮。
        for h in eng.history:
            for m in h["emitted"]:
                self.assertEqual(m.superstep, h["superstep"] + 1)

    def test_determinism_across_runs_and_policies(self):
        policies = [
            DefaultArrivalPolicy(),
            ScriptedArrivalPolicy(key=lambda m: (-m.value, m.sender, m.via_edge)),
            ScriptedArrivalPolicy(
                duplicates=lambda r, s, v: 2 if (r, s) == (2, 2) else 0
            ),
        ]
        baseline = solve(self.graph, self.pm, 0)
        for pol in policies:
            sol = solve(self.graph, self.pm, 0, pol)
            assert_solution_valid(self.graph, 0, sol)
            self.assertEqual(sol.kinds(), baseline.kinds())
            self.assertEqual(sol.finite_distances(), baseline.finite_distances())
            for v in self.graph.vertices:
                self.assertEqual(
                    sol.result_of(v).path_vertices,
                    baseline.result_of(v).path_vertices,
                )

    def test_matches_reference(self):
        sol = solve(self.graph, self.pm, 0)
        assert_matches_reference(self.graph, 0, sol)

    def test_single_vertex_graph(self):
        g = Graph(["s"], [])
        pm = PartitionMap({"s": 0})
        sol = solve(g, pm, "s")
        self.assertEqual(sol.result_of("s").kind, FINITE)
        self.assertEqual(sol.result_of("s").distance, 0)
        assert_solution_valid(g, "s", sol)

    def test_parallel_edges_pick_cheaper(self):
        g = Graph(
            [0, 1],
            [Edge("x", 0, 1, 7), Edge("y", 0, 1, 2), Edge("z", 0, 1, 9)],
        )
        pm = PartitionMap({0: "p0", 1: "p1"})
        sol = solve(g, pm, 0)
        r = sol.result_of(1)
        self.assertEqual(r.kind, FINITE)
        self.assertEqual(r.distance, 2)
        self.assertEqual(r.path_edges, ("y",))
        assert_matches_reference(g, 0, sol)


if __name__ == "__main__":
    unittest.main()
