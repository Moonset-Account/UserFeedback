"""剥离与逆序赋值的单元测试，包含度一顶点、环核、多度一顶点等边界。"""

import unittest

from staticdir.graph import (
    UNASSIGNED,
    assign_g_values,
    peel_hypergraph,
    peel_with_pivots,
)


class PeelHypergraphTest(unittest.TestCase):
    def test_single_edge_fully_peels(self):
        order, core = peel_hypergraph([(0, 1, 2)], 3)
        self.assertEqual(core, [])
        self.assertEqual(order, [0])

    def test_two_edges_sharing_two_vertices_fully_peels(self):
        # (0,1,2) 与 (1,3,4)：顶点 0、2、3、4 初始度为 1。
        order, core = peel_hypergraph([(0, 1, 2), (1, 3, 4)], 5)
        self.assertEqual(core, [])
        self.assertEqual(sorted(order), [0, 1])

    def test_pasch_is_minimal_2_core(self):
        # 4 条边、6 个顶点，每顶点度 2，没有任何度一顶点。
        pasch = [(0, 1, 2), (0, 3, 4), (1, 3, 5), (2, 4, 5)]
        order, core = peel_hypergraph(pasch, 6)
        self.assertEqual(order, [])
        self.assertEqual(sorted(core), [0, 1, 2, 3])

    def test_pasch_dropping_any_edge_peels_completely(self):
        pasch = [(0, 1, 2), (0, 3, 4), (1, 3, 5), (2, 4, 5)]
        for drop in range(4):
            sub = [e for i, e in enumerate(pasch) if i != drop]
            order, core = peel_hypergraph(sub, 6)
            self.assertEqual(core, [], f"删除边 {drop} 后应可完全剥离")
            self.assertEqual(len(order), 3)

    def test_parallel_pair_is_2_core_of_two_edges(self):
        # 两条边共享全部三个顶点（键不同允许）：每个顶点度 2。
        order, core = peel_hypergraph([(0, 1, 2), (0, 1, 2)], 3)
        self.assertEqual(order, [])
        self.assertEqual(sorted(core), [0, 1])

    def test_pivot_and_zero_fixed_vertices(self):
        # 一条边带两个度一顶点：触发顶点为枢轴，另一个度一顶点被预固定为 0。
        triples = [(0, 1, 2), (1, 3, 4)]
        order, pivots, zero_fixed, core = peel_with_pivots(triples, 5)
        self.assertEqual(core, [])
        self.assertEqual(len(order), 2)
        first_edge = order[0]
        first_pivot = pivots[0]
        self.assertIn(first_pivot, triples[first_edge])
        # 另一个度一顶点必须出现在 zero_fixed 中。
        other_degree_one = [
            v for v in triples[first_edge] if v != first_pivot
        ]
        self.assertTrue(any(v in zero_fixed for v in other_degree_one))

    def test_invalid_vertex_rejected(self):
        with self.assertRaises(ValueError):
            peel_hypergraph([(0, 1, 5)], 3)
        with self.assertRaises(ValueError):
            peel_hypergraph([(0, 1, 1)], 3)

    def test_unassigned_vertices_keep_sentinel(self):
        # 顶点 3、4 未被任何边触及，应保持哨兵值。
        triples = [(0, 1, 2)]
        order, _ = peel_hypergraph(triples, 5)
        g = assign_g_values(triples, 5, [0], order, 1)
        self.assertEqual(g[3], UNASSIGNED)
        self.assertEqual(g[4], UNASSIGNED)


class AssignGValuesTest(unittest.TestCase):
    def _solve_and_check(self, triples, m):
        n = len(triples)
        order, pivots, zero_fixed, core = peel_with_pivots(triples, m)
        self.assertEqual(core, [])
        target = list(range(n))
        g = assign_g_values(
            triples, m, target, order, n, pivots=pivots, zero_fixed=zero_fixed
        )
        for edge_idx, edge in enumerate(triples):
            self.assertNotIn(UNASSIGNED, (g[v] for v in edge))
            self.assertEqual(
                sum(g[v] for v in edge) % n,
                target[edge_idx],
                f"边 {edge_idx} 的 g 和未指向目标槽",
            )
        # 槽位恰好覆盖 0..n-1。
        self.assertEqual(
            sorted(sum(g[v] for v in edge) % n for edge in triples), list(range(n))
        )
        return g

    def test_tree_like_graph_assignment(self):
        triples = [(0, 1, 2), (1, 3, 4), (3, 5, 6)]
        self._solve_and_check(triples, 7)

    def test_multi_degree_one_edge_assignment(self):
        # 每条叶子边带两个度一顶点，验证正向预固定策略。
        triples = [(0, 1, 2), (0, 3, 4), (0, 5, 6)]
        self._solve_and_check(triples, 7)

    def test_larger_random_tree_assignment(self):
        # 手工构造的连通无环 3-均匀超图（每条新边至少带一个全新顶点）。
        triples = [
            (0, 1, 2),
            (2, 3, 4),
            (4, 5, 6),
            (6, 7, 8),
            (1, 9, 10),
        ]
        self._solve_and_check(triples, 11)

    def test_modulus_larger_than_edge_count_uses_slot_range(self):
        triples = [(0, 1, 2), (2, 3, 4)]
        order, pivots, zero_fixed, core = peel_with_pivots(triples, 5)
        target = [2, 0]  # 刻意不连续，验证任意目标槽都可解。
        g = assign_g_values(
            triples, 5, target, order, 5, pivots=pivots, zero_fixed=zero_fixed
        )
        for edge_idx, edge in enumerate(triples):
            self.assertEqual(sum(g[v] for v in edge) % 5, target[edge_idx])

    def test_pivot_length_mismatch_rejected(self):
        triples = [(0, 1, 2)]
        with self.assertRaises(ValueError):
            assign_g_values(triples, 3, [0], [0], 1, pivots=[5, 6])


if __name__ == "__main__":
    unittest.main()
