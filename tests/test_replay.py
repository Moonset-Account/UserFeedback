"""replay_plan 的违规检测与规划-回放一致性测试。"""

import unittest

from batch_planner import (
    Action,
    Graph,
    Node,
    PlanViolation,
    plan,
    replay_plan,
)
from batch_planner import (
    COMPUTE,
    GOAL_RESIDENT,
    GOAL_WRITTEN,
    READ,
    RELEASE,
    SPILL,
)


def diamond_graph():
    return Graph([
        Node("a", size=2, exec_cost=1, write_cost=1, read_cost=1),
        Node("b", size=3, exec_cost=2, write_cost=1, read_cost=1,
             parents=("a",)),
        Node("c", size=4, exec_cost=3, write_cost=1, read_cost=1,
             parents=("b",)),
    ])


class TestReplayViolations(unittest.TestCase):
    def test_compute_without_resident_parent_rejected(self):
        graph = diamond_graph()
        # 跳过 a 直接算 b。
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action(COMPUTE, "b")],
                        outputs=("b",))

    def test_compute_overflow_rejected(self):
        graph = diamond_graph()
        # a(2)+b(3)=5 > 上限 4。
        with self.assertRaises(PlanViolation):
            replay_plan(
                graph, 4,
                [Action(COMPUTE, "a"), Action(COMPUTE, "b")],
                outputs=("b",),
            )

    def test_spill_without_memory_copy_rejected(self):
        graph = diamond_graph()
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action(SPILL, "a")], outputs=("a",))

    def test_read_without_disk_copy_rejected(self):
        graph = diamond_graph()
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action(READ, "a")], outputs=("a",))

    def test_read_overflow_rejected(self):
        graph = Graph([
            Node("a", size=6, exec_cost=1, write_cost=1, read_cost=1),
        ])
        # 先算 a、落盘、释放，再以 5 的上限读回（6 > 5）。
        actions = [
            Action(COMPUTE, "a"),
            Action(SPILL, "a"),
            Action(RELEASE, "a"),
            Action(READ, "a"),
        ]
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 5, actions, outputs=("a",))

    def test_release_absent_node_rejected(self):
        graph = diamond_graph()
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action(RELEASE, "a")], outputs=())

    def test_resident_goal_not_met_rejected(self):
        graph = diamond_graph()
        # 算完 b 后释放，resident 目标失败。
        actions = [
            Action(COMPUTE, "a"),
            Action(COMPUTE, "b"),
            Action(RELEASE, "b"),
        ]
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, actions, outputs=("b",),
                        goal=GOAL_RESIDENT)

    def test_written_goal_not_met_rejected(self):
        graph = diamond_graph()
        actions = [Action(COMPUTE, "a"), Action(COMPUTE, "b")]
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, actions, outputs=("b",),
                        goal=GOAL_WRITTEN)

    def test_unknown_action_kind_rejected(self):
        graph = diamond_graph()
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action("teleport", "a")],
                        outputs=())

    def test_unknown_node_rejected(self):
        graph = diamond_graph()
        with self.assertRaises(PlanViolation):
            replay_plan(graph, 100, [Action(COMPUTE, "ghost")],
                        outputs=())


class TestPlannerReplayConsistency(unittest.TestCase):
    def test_every_returned_plan_passes_independent_replay(self):
        graph = diamond_graph()
        for limit in (5, 6, 7, 9, 100):
            for goal in (GOAL_RESIDENT, GOAL_WRITTEN):
                with self.subTest(limit=limit, goal=goal):
                    result = plan(graph, limit, outputs=("c",), goal=goal)
                    if not result.feasible:
                        continue
                    records = replay_plan(
                        graph, limit, result.actions,
                        outputs=("c",), goal=goal,
                    )
                    self.assertEqual(len(records), len(result.actions))
                    # 回放累计代价与规划总代价一致。
                    self.assertAlmostEqual(
                        records[-1].cumulative_cost, result.total_cost
                    )
                    for record in records:
                        self.assertTrue(record.within_limit)

    def test_replay_records_describe_resident_transitions(self):
        graph = diamond_graph()
        result = plan(graph, memory_limit=7, outputs=("c",),
                      goal=GOAL_RESIDENT)
        self.assertTrue(result.feasible)
        # 第一步 compute a：驻留集从空变为 (a,)。
        first = result.replay[0]
        self.assertEqual(first.resident_before, ())
        self.assertEqual(first.resident_after, ("a",))
        self.assertEqual(first.peak_resident, 2.0)
        # 最后一步后 c 在内存。
        self.assertIn("c", result.replay[-1].resident_after)

    def test_recompute_path_replays_from_absent_state(self):
        # 共享子表达式被释放后重算：回放必须允许 ABSENT -> MEMORY。
        graph = Graph([
            Node("x", size=1, exec_cost=5, write_cost=10, read_cost=10),
            Node("y", size=3, exec_cost=1, write_cost=10, read_cost=10,
                 parents=("x",)),
            Node("z", size=3, exec_cost=1, write_cost=10, read_cost=10,
                 parents=("x",)),
        ])
        result = plan(graph, memory_limit=5, outputs=("y", "z"),
                      goal=GOAL_WRITTEN)
        self.assertTrue(result.feasible)
        # 规划结果自身的回放已在 plan() 内完成；再独立回放一次确认幂等。
        records = replay_plan(graph, 5, result.actions,
                              outputs=("y", "z"), goal=GOAL_WRITTEN)
        self.assertEqual(len(records), len(result.actions))


if __name__ == "__main__":
    unittest.main()
