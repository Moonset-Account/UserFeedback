"""规划器基础场景：链式/菱形 DAG、目标子集、两种 goal 语义。

所有期望值均按题面语义手工核算，再由回放逐步核验驻留量。
"""

import math
import unittest

from batch_planner import (
    Action,
    Graph,
    Node,
    plan,
)
from batch_planner import COMPUTE, GOAL_RESIDENT, GOAL_WRITTEN, RELEASE, SPILL


def chain_graph():
    # a(2) -> b(3) -> c(4)
    return Graph([
        Node("a", size=2, exec_cost=1, write_cost=5, read_cost=6),
        Node("b", size=3, exec_cost=2, write_cost=7, read_cost=8,
             parents=("a",)),
        Node("c", size=4, exec_cost=3, write_cost=9, read_cost=10,
             parents=("b",)),
    ])


class TestAmpleMemory(unittest.TestCase):
    def test_chain_just_computes_in_topological_order(self):
        result = plan(chain_graph(), memory_limit=100)
        self.assertTrue(result.feasible)
        kinds = [(a.kind, a.node) for a in result.actions]
        self.assertEqual(kinds,
                         [(COMPUTE, "a"), (COMPUTE, "b"), (COMPUTE, "c")])
        self.assertTrue(math.isclose(result.total_cost, 6.0))
        # 回放：每一步驻留峰值单调反映"父结果+新结果"同时在内存。
        peaks = [r.peak_resident for r in result.replay]
        self.assertEqual(peaks, [2.0, 5.0, 9.0])
        self.assertTrue(all(r.within_limit for r in result.replay))
        self.assertTrue(math.isclose(result.peak_resident, 9.0))
        # 累计代价逐单调递增。
        cumulative = [r.cumulative_cost for r in result.replay]
        self.assertEqual(cumulative, [1.0, 3.0, 6.0])

    def test_diamond_shared_subexpression_computed_once(self):
        # x 被 y、z 共享；内存充裕时只应计算一次。
        graph = Graph([
            Node("x", size=1, exec_cost=10, write_cost=1, read_cost=1),
            Node("y", size=1, exec_cost=2, write_cost=1, read_cost=1,
                 parents=("x",)),
            Node("z", size=1, exec_cost=3, write_cost=1, read_cost=1,
                 parents=("x",)),
        ])
        result = plan(graph, memory_limit=100, outputs=("y", "z"),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible)
        compute_nodes = [a.node for a in result.actions if a.kind == COMPUTE]
        self.assertEqual(compute_nodes.count("x"), 1)
        # 必须把两个输出最终写出。
        spills = {a.node for a in result.actions if a.kind == SPILL}
        self.assertIn("y", spills)
        self.assertIn("z", spills)
        # 下界：exec 10+2+3 加上两次写出各 1。
        self.assertTrue(math.isclose(result.total_cost, 17.0))

    def test_output_subset_ignores_unrelated_nodes(self):
        graph = chain_graph()
        result = plan(graph, memory_limit=100, outputs=("b",))
        self.assertTrue(result.feasible)
        touched = {a.node for a in result.actions}
        self.assertNotIn("c", touched)
        self.assertTrue(math.isclose(result.total_cost, 3.0))

    def test_empty_outputs_is_zero_cost_plan(self):
        result = plan(chain_graph(), memory_limit=0, outputs=())
        self.assertTrue(result.feasible)
        self.assertEqual(result.actions, ())
        self.assertEqual(result.replay, ())
        self.assertEqual(result.total_cost, 0.0)

    def test_invalid_arguments(self):
        with self.assertRaises(TypeError):
            plan("not a graph", memory_limit=10)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan(chain_graph(), memory_limit=-1)
        with self.assertRaises(KeyError):
            plan(chain_graph(), memory_limit=10, outputs=("ghost",))
        with self.assertRaises(ValueError):
            plan(chain_graph(), memory_limit=10, goal="nonsense")
        with self.assertRaises(ValueError):
            plan(chain_graph(), memory_limit=10, outputs=("a", "a"))

    def test_more_than_ten_nodes_rejected(self):
        graph = Graph([Node(f"n{i}", 1, 0, 0, 0) for i in range(11)])
        with self.assertRaises(ValueError):
            plan(graph, memory_limit=100)


class TestGoalSemantics(unittest.TestCase):
    def test_resident_goal_keeps_outputs_in_memory_at_end(self):
        result = plan(chain_graph(), memory_limit=100, outputs=("c",),
                      goal=GOAL_RESIDENT)
        self.assertTrue(result.feasible)
        last = result.replay[-1]
        self.assertIn("c", last.resident_after)
        self.assertTrue(math.isclose(result.total_cost, 6.0))

    def test_written_goal_cheapest_without_keeping_residency(self):
        # 上限 7：c 计算需要 b+c=7，而 a+b 驻留时再加 c 会到 9，
        # 故算 c 前先零代价释放 a；written 目标最后把 c 写出。
        # 手工核算：compute a(1)+b(2)+c(3)，spill c(9)，共 15；
        # 这等于"执行代价下界 6 + c 写出 9"，无需任何读回或重算。
        graph = chain_graph()
        result = plan(graph, memory_limit=7, outputs=("c",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible)
        self.assertTrue(math.isclose(result.total_cost, 15.0))
        spills = [a.node for a in result.actions if a.kind == SPILL]
        self.assertEqual(spills, ["c"])
        self.assertIn(Action(RELEASE, "a"), result.actions)
        last = result.replay[-1]
        self.assertNotIn("a", last.resident_after)
        self.assertTrue(all(r.within_limit for r in result.replay))

    def test_resident_goal_infeasible_when_outputs_do_not_fit(self):
        # c 大小 4，上限 3：输出自身都放不下。
        result = plan(chain_graph(), memory_limit=3, outputs=("c",),
                      goal=GOAL_RESIDENT)
        self.assertFalse(result.feasible)
        self.assertEqual(result.blocker, "outputs")
        self.assertIn("内存上限", result.reason)

    def test_written_goal_allows_output_to_end_only_on_disk(self):
        # a(2) -> b(1)，上限 3：a+b 恰好 3 可计算；written 目标允许
        # 结束时内存中不再保留 b（只在盘上有一份）。
        graph = Graph([
            Node("a", size=2, exec_cost=1, write_cost=1, read_cost=1),
            Node("b", size=1, exec_cost=1, write_cost=1, read_cost=1,
                 parents=("a",)),
        ])
        result = plan(graph, memory_limit=3, outputs=("b",),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible)
        # compute a(1) + compute b(1) + spill b(1) = 3。
        self.assertTrue(math.isclose(result.total_cost, 3.0))
        self.assertTrue(all(r.within_limit for r in result.replay))


class TestReleaseAndRecompute(unittest.TestCase):
    def test_zero_cost_release_used_when_tight(self):
        # 上限恰好等于 a+b=5：计算 c 前必须先释放 a。
        result = plan(chain_graph(), memory_limit=7, outputs=("c",),
                      goal=GOAL_RESIDENT)
        self.assertTrue(result.feasible)
        self.assertIn(Action(RELEASE, "a"), result.actions)
        # 无落盘动作（释放后 a 不再被需要）。
        self.assertNotIn(SPILL, [a.kind for a in result.actions])
        self.assertTrue(math.isclose(result.total_cost, 6.0))
        # 释放 a 后驻留量下降，回放记录可核验。
        release_step = next(r for r in result.replay
                            if r.action == Action(RELEASE, "a"))
        self.assertEqual(release_step.resident_after, ("b",))
        self.assertEqual(release_step.step_cost, 0.0)


if __name__ == "__main__":
    unittest.main()
