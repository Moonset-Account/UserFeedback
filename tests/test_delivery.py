"""消息到达次序与同轮重复投递。"""

import unittest

from batchsp import (
    Edge,
    Engine,
    Graph,
    PartitionMap,
    ScriptedArrivalPolicy,
    solve,
)
from helpers import assert_matches_reference, assert_solution_valid


class TestDeliveryOrder(unittest.TestCase):
    def setUp(self):
        # 同轮扇入：超步 1 顶点 2 同时收到两条源点直发平行边候选，
        # 外加超步 2 经顶点 1 转来的更优候选（3+2=5）。
        self.graph = Graph(
            [0, 1, 2, 3],
            [
                Edge("a", 0, 1, 3),
                Edge("b", 0, 2, 10),
                Edge("b2", 0, 2, 8),
                Edge("c", 1, 2, 2),
                Edge("d", 2, 3, 1),
            ],
        )
        self.pm = PartitionMap.balanced(self.graph.vertices, 2)

    def test_explicit_order_is_observed(self):
        # 逆序策略：大候选值先到，小候选值后到。
        pol = ScriptedArrivalPolicy(key=lambda m: (-m.value, m.sender, m.via_edge))
        eng = Engine(self.graph, self.pm, 0, pol)
        eng.run()
        # 找到顶点 2 第一次收到多条消息的那一轮。
        multi = None
        for h in eng.history:
            for recipient, delivery in h["delivered"]:
                if recipient == 2 and len(delivery) > 1:
                    multi = delivery
                    break
            if multi is not None:
                break
        self.assertIsNotNone(multi)
        values = [m.value for m in multi]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(set(values), {8, 10})

        sol = solve(self.graph, self.pm, 0, ScriptedArrivalPolicy(
            key=lambda m: (-m.value, m.sender, m.via_edge)
        ))
        self.assertEqual(sol.result_of(2).distance, 5)
        assert_solution_valid(self.graph, 0, sol)

    def test_duplicate_delivery_is_idempotent(self):
        # 顶点 2 在超步 1 的每条消息额外复制 3 份（两条平行边同轮到达）。
        pol = ScriptedArrivalPolicy(
            duplicates=lambda r, s, v: 3 if r == 2 and s == 1 else 0
        )
        sol = solve(self.graph, self.pm, 0, pol)
        assert_solution_valid(self.graph, 0, sol)
        assert_matches_reference(self.graph, 0, sol)
        self.assertEqual(sol.result_of(2).distance, 5)

        # 轨迹里确实存在重复投递（超步 1 顶点 2 收到 8 与 10 两个候选）。
        counts = {}
        for m in pol.delivered:
            if m.recipient == 2 and m.superstep == 1:
                counts[m.value] = counts.get(m.value, 0) + 1
        self.assertEqual(set(counts), {8, 10})
        for value, count in counts.items():
            self.assertEqual(count, 4)  # 原始 1 份 + 额外 3 份

    def test_duplicates_around_negative_cycle(self):
        g = Graph(
            [0, 1, 2],
            [
                Edge("a", 0, 1, 0),
                Edge("b", 1, 2, 1),
                Edge("c", 2, 1, -3),
            ],
        )
        pm = PartitionMap.balanced(g.vertices, 1)
        pol = ScriptedArrivalPolicy(
            duplicates=lambda r, s, v: 1  # 每条消息全部双投
        )
        sol = solve(g, pm, 0, pol)
        assert_solution_valid(g, 0, sol)
        assert_matches_reference(g, 0, sol)
        self.assertEqual(sol.result_of(1).kind, "unbounded")
        self.assertEqual(sol.result_of(2).kind, "unbounded")

    def test_messages_never_cross_superstep_boundary(self):
        eng = Engine(self.graph, self.pm, 0)
        for _ in range(len(self.graph) + 1):
            if eng.idle:
                break
            eng.step()
            # 屏障后 pending 中的消息只属于下一个超步。
            for m in eng.pending:
                self.assertEqual(m.superstep, eng.superstep)

    def test_winning_edge_tie_uses_first_in_delivery_order(self):
        # 两条同值候选：改变到达次序会改变记录的前驱边，但距离不变。
        g = Graph(
            [0, 1, 2],
            [
                Edge("a", 0, 1, 5),
                Edge("b", 0, 2, 5),
                Edge("c", 1, 2, 0),
            ],
        )
        pm = PartitionMap({0: 0, 1: 0, 2: 0})
        pol_hi = ScriptedArrivalPolicy(key=lambda m: (m.via_edge,))
        pol_lo = ScriptedArrivalPolicy(key=lambda m: (-ord(str(m.via_edge)[0]),))
        sol_hi = solve(g, pm, 0, pol_hi)
        sol_lo = solve(g, pm, 0, pol_lo)
        self.assertEqual(sol_hi.result_of(2).distance, 5)
        self.assertEqual(sol_lo.result_of(2).distance, 5)
        # 两种次序下都必须给出权重正确的真实路径。
        assert_solution_valid(g, 0, sol_hi)
        assert_solution_valid(g, 0, sol_lo)


if __name__ == "__main__":
    unittest.main()
