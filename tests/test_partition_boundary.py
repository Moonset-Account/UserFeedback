"""屏障边界：同分片内部也不允许读到本轮的新距离。"""

import unittest

from batchsp import Edge, Engine, Graph, PartitionMap, solve
from helpers import assert_matches_reference, assert_solution_valid


class TestPartitionBoundary(unittest.TestCase):
    def test_intra_partition_update_not_visible_within_round(self):
        # 所有顶点在同一分片。0->1->2->3 是一条链，边权全 1。
        # 若同分片内顶点 1 的本轮新值能立即被顶点 2 使用，
        # 顶点 3 在超步 2 就会收到值；正确 BSP 下超步 2 时它的收件箱为空，
        # 它最早在超步 3 被更新。
        g = Graph(
            [0, 1, 2, 3],
            [
                Edge("a", 0, 1, 1),
                Edge("b", 1, 2, 1),
                Edge("c", 2, 3, 1),
            ],
        )
        pm = PartitionMap({v: 0 for v in g.vertices})
        eng = Engine(g, pm, 0)
        eng.run()

        first_update = {}
        for h in eng.history:
            for v, d in h["updated"].items():
                first_update.setdefault(v, h["superstep"])
        self.assertEqual(first_update, {0: 0, 1: 1, 2: 2, 3: 3})

        # 每轮的更新距离严格等于超步编号（每轮只推进一条边）。
        for h in eng.history:
            for v, d in h["updated"].items():
                self.assertEqual(d, h["superstep"])

        sol = solve(g, pm, 0)
        assert_solution_valid(g, 0, sol)
        self.assertEqual(sol.finite_distances(), {0: 0, 1: 1, 2: 2, 3: 3})

    def test_cross_partition_same_barrier_semantics(self):
        # 与上例同构，但每个顶点一个分片：跨片消息同样要等屏障。
        g = Graph(
            [0, 1, 2, 3],
            [
                Edge("a", 0, 1, 1),
                Edge("b", 1, 2, 1),
                Edge("c", 2, 3, 1),
            ],
        )
        pm = PartitionMap({v: v for v in g.vertices})
        sol = solve(g, pm, 0)
        self.assertEqual(sol.finite_distances(), {0: 0, 1: 1, 2: 2, 3: 3})
        assert_matches_reference(g, 0, sol)

    def test_partition_layout_does_not_change_answer(self):
        g = Graph(
            [0, 1, 2, 3, 4],
            [
                Edge("a", 0, 1, 4),
                Edge("b", 0, 2, 2),
                Edge("c", 2, 1, -3),
                Edge("d", 1, 3, 1),
                Edge("e", 2, 4, 5),
                Edge("f", 3, 4, -2),
            ],
        )
        layouts = [
            PartitionMap({v: 0 for v in g.vertices}),
            PartitionMap({v: v for v in g.vertices}),
            PartitionMap.balanced(g.vertices, 2),
            PartitionMap.balanced(g.vertices, 3),
        ]
        base = solve(g, layouts[0], 0)
        for pm in layouts[1:]:
            sol = solve(g, pm, 0)
            assert_solution_valid(g, 0, sol)
            self.assertEqual(sol.kinds(), base.kinds())
            self.assertEqual(sol.finite_distances(), base.finite_distances())

    def test_snapshot_immutability_after_capture(self):
        g = Graph(
            [0, 1, 2],
            [Edge("a", 0, 1, 1), Edge("b", 1, 2, -4)],
        )
        pm = PartitionMap.balanced(g.vertices, 2)
        eng = Engine(g, pm, 0)
        eng.step()
        snap = eng.snapshot()
        eng.step()
        # 已捕获的快照不受后续超步影响。
        self.assertEqual(snap.superstep, 1)
        self.assertEqual(snap.distances, {0: 0})
        self.assertEqual(len(snap.pending), 1)
        self.assertEqual(snap.pending[0].recipient, 1)

    def test_invalid_partition_mapping_rejected(self):
        g = Graph([0, 1], [Edge("a", 0, 1, 1)])
        with self.assertRaises(KeyError):
            Engine(g, PartitionMap({0: "p"}), 0)
        with self.assertRaises(KeyError):
            Engine(g, PartitionMap({0: "p", 1: "q"}), 7)


if __name__ == "__main__":
    unittest.main()
