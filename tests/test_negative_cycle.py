"""负环：三分类、具体负环见证、上游与隔壁点不受影响。"""

import unittest

from batchsp import (
    Edge,
    Engine,
    Graph,
    PartitionMap,
    UNBOUNDED,
    UNREACHABLE,
    FINITE,
    solve,
)
from helpers import (
    assert_matches_reference,
    assert_solution_valid,
    assert_witness,
    path_weight,
)


def cycle_graph():
    # 0 ->1-> 2 <->3 (2->3 权1, 3->2 权-3，环权 -2)
    # 2->5；4->5（4 不可达）；0->6 独立支路
    return Graph(
        [0, 1, 2, 3, 4, 5, 6],
        [
            Edge("a", 0, 1, 0),
            Edge("b", 1, 2, 2),
            Edge("c", 2, 3, 1),
            Edge("d", 3, 2, -3),
            Edge("e", 2, 5, 10),
            Edge("f", 4, 5, 1),
            Edge("g", 0, 6, 7),
        ],
    )


class TestNegativeCycle(unittest.TestCase):
    def setUp(self):
        self.graph = cycle_graph()
        # 刻意把环上点与上游点放进同一分片，验证不互相污染。
        self.pm = PartitionMap(
            {0: "A", 1: "A", 2: "A", 3: "B", 4: "B", 5: "B", 6: "C"}
        )

    def test_classification(self):
        sol = solve(self.graph, self.pm, 0)
        kinds = sol.kinds()
        self.assertEqual(kinds[0], FINITE)
        self.assertEqual(kinds[1], FINITE)       # 负环上游，仍结算
        self.assertEqual(kinds[2], UNBOUNDED)
        self.assertEqual(kinds[3], UNBOUNDED)
        self.assertEqual(kinds[5], UNBOUNDED)    # 环的下游
        self.assertEqual(kinds[6], FINITE)       # 隔壁独立支路
        self.assertEqual(kinds[4], UNREACHABLE)
        # 上游/隔壁点的有限代价正确。
        self.assertEqual(sol.result_of(1).distance, 0)
        self.assertEqual(sol.result_of(6).distance, 7)

    def test_witness_is_concrete_negative_cycle(self):
        sol = solve(self.graph, self.pm, 0)
        for v in (2, 3, 5):
            w = sol.result_of(v).witness
            assert_witness(self.graph, 0, v, w)
            self.assertEqual(set(w.cycle_vertices), {2, 3})
            self.assertEqual(w.cycle_weight, -2)
        # 环上点的 tail 为空路径；下游点 tail 非空。
        self.assertEqual(sol.result_of(2).witness.tail_vertices, (2,))
        self.assertEqual(
            sol.result_of(5).witness.tail_vertices, (2, 5)
        )
        # 源到环的路径是真实存在的 0->1->2。
        w2 = sol.result_of(2).witness
        self.assertEqual(w2.source_path_vertices, (0, 1, 2))
        self.assertEqual(
            path_weight(
                self.graph,
                w2.source_path_vertices,
                w2.source_path_edges,
            ),
            2,
        )

    def test_upstream_and_neighbor_partition_still_settled(self):
        sol = solve(self.graph, self.pm, 0)
        r1 = sol.result_of(1)
        r6 = sol.result_of(6)
        self.assertEqual(r1.kind, FINITE)
        self.assertEqual(r1.path_vertices, (0, 1))
        self.assertEqual(r6.kind, FINITE)
        self.assertEqual(r6.path_vertices, (0, 6))
        assert_solution_valid(self.graph, 0, sol)

    def test_nth_superstep_seeds_identify_cycle_reachables(self):
        eng = Engine(self.graph, self.pm, 0)
        eng.run()
        n = len(self.graph)
        self.assertEqual(eng.history[-1]["superstep"], n)
        seeds = set(eng.history[-1]["updated"])
        # 种子至少覆盖环上顶点；其前向闭包等于全部无界点。
        self.assertTrue({2, 3} & seeds)
        reachable_from_seeds = set()
        stack = list(seeds)
        while stack:
            u = stack.pop()
            if u in reachable_from_seeds:
                continue
            reachable_from_seeds.add(u)
            stack.extend(e.dst for e in self.graph.outgoing(u))
        self.assertEqual(reachable_from_seeds, {2, 3, 5})

    def test_self_loop_negative(self):
        g = Graph(
            [0, 1],
            [Edge("loop", 0, 0, -1), Edge("out", 0, 1, 5)],
        )
        pm = PartitionMap({0: 0, 1: 1})
        sol = solve(g, pm, 0)
        self.assertEqual(sol.result_of(0).kind, UNBOUNDED)
        self.assertEqual(sol.result_of(1).kind, UNBOUNDED)
        w = sol.result_of(0).witness
        assert_witness(g, 0, 0, w)
        self.assertEqual(w.cycle_vertices, (0,))
        self.assertEqual(w.cycle_edges, ("loop",))
        self.assertEqual(w.cycle_weight, -1)
        assert_matches_reference(g, 0, sol)

    def test_zero_and_positive_cycles_are_finite(self):
        g = Graph(
            [0, 1, 2],
            [
                Edge("a", 0, 1, 2),
                Edge("b", 1, 2, 3),
                Edge("zero", 2, 1, -3),   # 1->2->1 权 0
                Edge("pos", 1, 1, 4),     # 正自环
            ],
        )
        pm = PartitionMap.balanced(g.vertices, 1)
        sol = solve(g, pm, 0)
        self.assertEqual(sol.result_of(0).kind, FINITE)
        self.assertEqual(sol.result_of(1).kind, FINITE)
        self.assertEqual(sol.result_of(2).kind, FINITE)
        self.assertEqual(sol.result_of(1).distance, 2)
        self.assertEqual(sol.result_of(2).distance, 5)
        self.assertTrue(eng_idle(g, pm, 0))
        assert_matches_reference(g, 0, sol)

    def test_unreachable_negative_cycle(self):
        # 负环在源不可达的连通分量里，源点不受影响。
        g = Graph(
            [0, 1, 2, 3],
            [
                Edge("a", 0, 1, 1),
                Edge("b", 2, 3, 1),
                Edge("c", 3, 2, -2),
            ],
        )
        pm = PartitionMap.balanced(g.vertices, 2)
        sol = solve(g, pm, 0)
        self.assertEqual(sol.kinds(), {
            0: FINITE, 1: FINITE, 2: UNREACHABLE, 3: UNREACHABLE
        })
        assert_solution_valid(g, 0, sol)

    def test_unbounded_means_arbitrarily_negative(self):
        # “可降到任意负值”：沿见证 源->环->点 走，再把负环绕行 k 次，
        # 得到的简单可走路径代价随 k 趋于负无穷。
        sol = solve(self.graph, self.pm, 0)
        for vertex in (2, 3, 5):
            w = sol.result_of(vertex).witness
            base = (
                path_weight(
                    self.graph,
                    w.source_path_vertices,
                    w.source_path_edges,
                )
                + path_weight(
                    self.graph,
                    w.tail_vertices,
                    w.tail_edges,
                )
            )
            costs = [base + k * w.cycle_weight for k in (1, 5, 100)]
            self.assertEqual(costs, sorted(costs, reverse=True))  # 严格递减
            self.assertLess(costs[-1], -100)                       # 可任意小

    def test_matches_reference(self):
        sol = solve(self.graph, self.pm, 0)
        assert_matches_reference(self.graph, 0, sol)


def eng_idle(g, pm, source):
    eng = Engine(g, pm, source)
    eng.run()
    return eng.idle


if __name__ == "__main__":
    unittest.main()
