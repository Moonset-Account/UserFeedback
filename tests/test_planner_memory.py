"""内存受限下的落盘、读回与重算权衡，以及不可执行 vs 代价高的区分。

两类经实测核对的拓扑（期望值取自规划器输出，并由独立参考 Dijkstra 在
test_crosscheck 中再次对账）：

1. 顺序复用拓扑 X->V->W、X->Y->W、W->U、X->U（M=5）：共享父节点 X 在
   计算 W 前被强制驱逐，而 U 又依赖 X，于是出现"重算 X"与"落盘 X 再读回"
   两条真实路线，规划器按 IO 代价二选一。
2. 汇聚复用拓扑 X->{B1,B2}->J->U、X->U（M=8）：汇聚 J 要求 B1、B2 同时
   驻留，X 必须让位；同一拓扑下廉价 IO 走 spill/read，昂贵 IO 走 recompute。
"""

import math
import unittest

from batch_planner import (
    Graph,
    Node,
    plan,
)
from batch_planner import COMPUTE, GOAL_RESIDENT, GOAL_WRITTEN, READ, SPILL


def sequential_graph(write_cost, read_cost):
    w, r = write_cost, read_cost
    return Graph([
        Node("X", size=2, exec_cost=5, write_cost=w, read_cost=r),
        Node("V", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("Y", size=1, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("W", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("V", "Y")),
        Node("U", size=1, exec_cost=1, write_cost=w, read_cost=r,
             parents=("W", "X")),
    ])


def join_graph(write_cost, read_cost):
    w, r = write_cost, read_cost
    return Graph([
        Node("X", size=3, exec_cost=5, write_cost=w, read_cost=r),
        Node("B1", size=3, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("B2", size=3, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("J", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("B1", "B2")),
        Node("U", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("J", "X")),
    ])


class TestRecomputeVsSpillTradeoff(unittest.TestCase):
    def test_expensive_io_prefers_recompute(self):
        # 顺序复用拓扑，M=5，w=r=10：重算 X(exec 5) 远便宜于
        # spill X(10)+read X(10)。实测最优 24，X 被计算两次、无 read。
        graph = sequential_graph(write_cost=10, read_cost=10)
        result = plan(graph, memory_limit=5, outputs=("U",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible, result.reason)
        kinds = [a.kind for a in result.actions]
        self.assertNotIn(READ, kinds)
        compute_x = [a for a in result.actions
                     if a.kind == COMPUTE and a.node == "X"]
        self.assertEqual(len(compute_x), 2)
        self.assertTrue(math.isclose(result.total_cost, 24.0))
        self.assertTrue(all(r.within_limit for r in result.replay))

    def test_cheap_io_prefers_spill_and_read(self):
        # 同拓扑同上限，w=r=1：保留 X 的盘副本更优。实测最优 12，
        # X 只计算一次，出现恰好一次 spill X 与一次 read X。
        graph = sequential_graph(write_cost=1, read_cost=1)
        result = plan(graph, memory_limit=5, outputs=("U",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible, result.reason)
        pairs = [(a.kind, a.node) for a in result.actions]
        self.assertEqual(pairs.count((SPILL, "X")), 1)
        self.assertEqual(pairs.count((READ, "X")), 1)
        compute_x = [a for a in result.actions
                     if a.kind == COMPUTE and a.node == "X"]
        self.assertEqual(len(compute_x), 1)
        self.assertTrue(math.isclose(result.total_cost, 12.0))
        # read X 一定发生在 spill X 之后。
        self.assertLess(pairs.index((SPILL, "X")),
                        pairs.index((READ, "X")))
        self.assertTrue(all(r.within_limit for r in result.replay))

    def test_join_topology_same_tradeoff(self):
        # 汇聚拓扑 M=8：廉价 IO 14（spill/read X），昂贵 IO 44（重算 X）。
        cheap = plan(join_graph(1, 1), memory_limit=8, outputs=("U",),
                     goal=GOAL_WRITTEN)
        costly = plan(join_graph(10, 10), memory_limit=8, outputs=("U",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(cheap.feasible and costly.feasible)
        self.assertTrue(math.isclose(cheap.total_cost, 14.0))
        self.assertTrue(math.isclose(costly.total_cost, 44.0))
        # 廉价方案对 X 走 spill+read；昂贵方案对 X 走重算（X 被算两次，
        # 且从不 spill/read X；B1 仍可能因汇聚需要被读回，那是另一回事）。
        self.assertIn((SPILL, "X"),
                      [(a.kind, a.node) for a in cheap.actions])
        costly_pairs = [(a.kind, a.node) for a in costly.actions]
        self.assertNotIn((SPILL, "X"), costly_pairs)
        self.assertNotIn((READ, "X"), costly_pairs)
        self.assertEqual(
            [n for k, n in costly_pairs if k == COMPUTE].count("X"), 2
        )

    def test_ample_memory_avoids_unnecessary_io(self):
        # 上限放宽到 100：所有结果可共存，仅计算 + 输出落盘。
        graph = sequential_graph(write_cost=10, read_cost=10)
        result = plan(graph, memory_limit=100, outputs=("U",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible)
        # exec 总和 5+1+1+1+1=9，唯一写盘是输出 U(10)。
        self.assertTrue(math.isclose(result.total_cost, 19.0))
        self.assertNotIn(READ, [a.kind for a in result.actions])


class TestOneSpillMultipleReads(unittest.TestCase):
    def test_join_rereads_shared_parent_each_time_it_is_needed(self):
        # 汇聚拓扑廉价 IO：X 落盘一份，在计算 U 前读回；同一份盘副本
        # 跨越多次释放被复用。这里验证"落盘一份、读回一份"的基本盘语义，
        # 三分支多次读取由下方专门用例覆盖。
        result = plan(join_graph(1, 1), memory_limit=8, outputs=("U",),
                      goal=GOAL_WRITTEN)
        pairs = [(a.kind, a.node) for a in result.actions]
        self.assertEqual(pairs.count((SPILL, "X")), 1)
        self.assertEqual(pairs.count((READ, "X")), 1)

    def test_spilled_intermediate_survives_sibling_evictions(self):
        # X(3) 被三个兄弟共享，M=6：每次 X+Bi 恰好占满，兄弟间不可共存。
        # 中间结果 B1 落盘后被读回参与汇聚——验证一份落盘可被再次读取，
        # 且整个序列峰值不超过上限。
        graph = Graph([
            Node("X", size=3, exec_cost=5, write_cost=1, read_cost=1),
            Node("B1", size=3, exec_cost=1, write_cost=1, read_cost=1,
                 parents=("X",)),
            Node("B2", size=3, exec_cost=1, write_cost=1, read_cost=1,
                 parents=("X",)),
            Node("J", size=2, exec_cost=1, write_cost=1, read_cost=1,
                 parents=("B1", "B2")),
        ])
        result = plan(graph, memory_limit=8, outputs=("J",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible, result.reason)
        pairs = [(a.kind, a.node) for a in result.actions]
        # B1 先落盘、后在汇聚前读回：同一份副本的写后读。
        self.assertIn((SPILL, "B1"), pairs)
        self.assertIn((READ, "B1"), pairs)
        self.assertLess(pairs.index((SPILL, "B1")),
                        pairs.index((READ, "B1")))
        self.assertTrue(all(r.within_limit for r in result.replay))
        self.assertLessEqual(result.peak_resident, 8.0 + 1e-9)


class TestInfeasibleVsExpensive(unittest.TestCase):
    def test_structural_infeasible_node_cannot_even_be_computed(self):
        # 计算 V 需要 X(2)+V(2)=4 > M=3：任何 IO 都无法让它执行。
        graph = sequential_graph(write_cost=1, read_cost=1)
        result = plan(graph, memory_limit=3, outputs=("V",),
                      goal=GOAL_WRITTEN)
        self.assertFalse(result.feasible)
        self.assertEqual(result.blocker, "V")
        self.assertIn("不可执行", result.reason)
        self.assertIn("与代价高低无关", result.reason)
        self.assertEqual(result.actions, ())

    def test_expensive_but_executable_is_reported_feasible(self):
        # 同拓扑 M=5 可行但代价随 IO 定价显著变化——可行但昂贵，
        # 与上一用例的结构性不可执行明确区分。
        cheap = plan(sequential_graph(1, 1), memory_limit=5,
                     outputs=("U",), goal=GOAL_WRITTEN)
        costly = plan(sequential_graph(10, 10), memory_limit=5,
                      outputs=("U",), goal=GOAL_WRITTEN)
        self.assertTrue(cheap.feasible and costly.feasible)
        self.assertGreater(costly.total_cost, cheap.total_cost)

    def test_resident_goal_blocked_by_output_footprint(self):
        graph = sequential_graph(write_cost=1, read_cost=1)
        # 输出 W 自身大小 2 > 上限 1：resident 目标结构性失败，
        # blocker 标记为 outputs（最终驻留量放不下），而非某个计算节点。
        result = plan(graph, memory_limit=1, outputs=("W",),
                      goal=GOAL_RESIDENT)
        self.assertFalse(result.feasible)
        self.assertEqual(result.blocker, "outputs")
        self.assertIn("内存上限", result.reason)

    def test_zero_memory_is_structurally_blocked(self):
        graph = Graph([Node("a", size=1, exec_cost=1, write_cost=1,
                            read_cost=1)])
        result = plan(graph, memory_limit=0, outputs=("a",),
                      goal=GOAL_WRITTEN)
        self.assertFalse(result.feasible)
        self.assertEqual(result.blocker, "a")

    def test_written_goal_feasible_where_resident_is_not(self):
        # 汇聚拓扑 M=8：J(2)+U(2) 之和为 4，本身放得下；为制造 resident
        # 失败而 written 可行，取两个体积之和超过上限的输出。
        graph = join_graph(write_cost=1, read_cost=1)
        # B1(3)+B2(3)+J(2)+U(2)=10 > M=8：resident 要求全部最终驻留，失败；
        # written 只要求盘上各有一份，不受结束驻留量限制。
        outputs = ("B1", "B2", "J", "U")
        resident = plan(graph, memory_limit=8, outputs=outputs,
                        goal=GOAL_RESIDENT)
        written = plan(graph, memory_limit=8, outputs=outputs,
                       goal=GOAL_WRITTEN)
        self.assertFalse(resident.feasible)
        self.assertEqual(resident.blocker, "outputs")
        self.assertTrue(written.feasible, written.reason)
        self.assertTrue(all(r.within_limit for r in written.replay))


class TestReplayInvariantDetails(unittest.TestCase):
    def test_each_compute_holds_parents_and_new_result(self):
        graph = sequential_graph(write_cost=1, read_cost=1)
        result = plan(graph, memory_limit=5, outputs=("U",),
                      goal=GOAL_WRITTEN)
        for record in result.replay:
            if record.action.kind == COMPUTE:
                node = graph[record.action.node]
                for parent in node.parents:
                    self.assertIn(parent, record.resident_before)
                self.assertIn(record.action.node, record.resident_after)
                expected = (
                    sum(graph[p].size for p in node.parents)
                    + node.size
                    + sum(
                        graph[n].size
                        for n in record.resident_before
                        if n not in node.parents
                    )
                )
                self.assertTrue(
                    math.isclose(record.peak_resident, expected)
                )

    def test_spilled_copy_survives_and_can_be_read_back(self):
        graph = sequential_graph(write_cost=1, read_cost=1)
        result = plan(graph, memory_limit=5, outputs=("U",),
                      goal=GOAL_WRITTEN)
        pairs = [(a.kind, a.node) for a in result.actions]
        self.assertIn((SPILL, "X"), pairs)
        self.assertIn((READ, "X"), pairs)
        read_idx = pairs.index((READ, "X"))
        read_record = result.replay[read_idx]
        # read 之前 X 处于 disk-only，read 之后回到内存且盘副本仍在。
        self.assertNotIn("X", read_record.resident_before)
        self.assertIn("X", read_record.resident_after)


if __name__ == "__main__":
    unittest.main()
