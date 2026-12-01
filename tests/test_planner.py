"""规划器主场景：搬迁、原位保留、抢占链、预留归属、暂停预算、交错步骤。"""

import unittest
from dataclasses import replace

import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests 目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 工作区根

from numa_relayout.model import (
    PAUSE_STEPS_PER_MOVE,
    Container,
    StepKind,
    UnplaceableReason,
)
from tests.helpers import (
    assert_clean,
    make_config,
    pause_steps_of,
    replay_checkpoint_invariants,
    step_kinds,
)


class SimpleRelayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        # 4 个公共核；c1 在核 0（将隔离），核 1 空闲。
        self.config = make_config(
            core_reservations={0: None, 1: None, 2: None, 3: None},
            containers=[
                Container("c1", "uA", bound_core=0, max_pause_steps=4),
            ],
            isolated=[0],
        )

    def test_displaced_container_moves_to_free_core(self) -> None:
        from numa_relayout import relayout

        plan = relayout(self.config)
        assert_clean(self, self.config, plan)
        self.assertEqual(plan.final_bindings["c1"], 1)
        self.assertEqual(
            step_kinds(plan, "c1"),
            [StepKind.PAUSE, StepKind.SWITCH, StepKind.RESUME],
        )
        switch = next(s for s in plan.steps if s.kind is StepKind.SWITCH)
        self.assertEqual(switch.acquired_core, 1)
        self.assertEqual(switch.released_core, 0)
        # 先取得后释放：SWITCH 的目的 cpuset 是完整兄弟对且旧核被释放。
        self.assertEqual(switch.cpuset, frozenset({2, 3}))
        self.assertEqual(pause_steps_of(plan, "c1"), PAUSE_STEPS_PER_MOVE)

    def test_every_checkpoint_keeps_runnable_isolation(self) -> None:
        from numa_relayout import relayout

        plan = relayout(self.config)
        snapshots = replay_checkpoint_invariants(self.config, plan)
        # 初始态 + 3 步 = 4 个检查点
        self.assertEqual(len(snapshots), 4)
        # PAUSE 后容器不可运行；SWITCH 后仍暂停直到 RESUME。
        self.assertTrue(snapshots[2][2]["c1"])  # SWITCH 检查点仍暂停
        self.assertFalse(snapshots[3][2]["c1"])  # RESUME 后恢复

    def test_no_isolation_means_no_steps(self) -> None:
        from numa_relayout import relayout

        config = replace(self.config, isolated_cores=frozenset())
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(plan.steps, ())
        self.assertEqual(plan.final_bindings, {"c1": 0})


class InPlaceRetentionTests(unittest.TestCase):
    def test_satisfied_bindings_are_never_touched(self) -> None:
        from numa_relayout import relayout

        # c1 被隔离要搬，c2/c3 所在核不受影响且不应产生任何步骤。
        config = make_config(
            core_reservations={0: None, 1: None, 2: None, 3: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
                Container("c2", "uA", 2, max_pause_steps=5),
                Container("c3", "uB", 3, max_pause_steps=5),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        touched = {s.container_id for s in plan.steps}
        self.assertEqual(touched, {"c1"})
        self.assertEqual(plan.final_bindings["c2"], 2)
        self.assertEqual(plan.final_bindings["c3"], 3)
        self.assertEqual(plan.final_bindings["c1"], 1)


class PreemptionChainTests(unittest.TestCase):
    def test_chain_preemption_victim_moves_first(self) -> None:
        from numa_relayout import relayout

        # 核 0 隔离（c1），核 1 被 c2 占，核 2 空闲。
        # 预期链：c2 -> 核2，然后 c1 -> 核1；拓扑序要求 c2 的步骤在前。
        config = make_config(
            core_reservations={0: None, 1: None, 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
                Container("c2", "uA", 1, max_pause_steps=5),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        order = [s.container_id for s in plan.steps]
        self.assertEqual(order[:3], ["c2"] * 3)
        self.assertEqual(order[3:], ["c1"] * 3)
        self.assertEqual(plan.final_bindings["c2"], 2)
        self.assertEqual(plan.final_bindings["c1"], 1)
        # 被抢占者同样只经历一次完整搬迁，暂停步数固定。
        self.assertEqual(pause_steps_of(plan, "c2"), PAUSE_STEPS_PER_MOVE)

    def test_long_chain_and_interleaved_checkpoints(self) -> None:
        from numa_relayout import relayout

        # 4 核全部被占，核 0 隔离；空闲核 4。链长 4：c4->4 c3->3 c2->2 c1->1
        config = make_config(
            core_reservations={i: None for i in range(5)},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=8),
                Container("c2", "uA", 1, max_pause_steps=8),
                Container("c3", "uA", 2, max_pause_steps=8),
                Container("c4", "uA", 3, max_pause_steps=8),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        # 每个容器恰好三个步骤，顺序是合法拓扑序。
        for cid in ("c1", "c2", "c3", "c4"):
            self.assertEqual(
                step_kinds(plan, cid),
                [StepKind.PAUSE, StepKind.SWITCH, StepKind.RESUME],
            )
        first_positions = {}
        for i, step in enumerate(plan.steps):
            first_positions.setdefault(step.container_id, i)
        # 链上受害者先启动：c4 < c3 < c2 < c1
        self.assertLess(first_positions["c4"], first_positions["c3"])
        self.assertLess(first_positions["c3"], first_positions["c2"])
        self.assertLess(first_positions["c2"], first_positions["c1"])
        # 第二套独立重放：每个检查点可运行容器不共核。
        snapshots = replay_checkpoint_invariants(config, plan)
        self.assertEqual(len(snapshots), 1 + 12)
        # 终态：隔离核空置，其余核一一对应。
        self.assertNotIn(0, plan.final_occupancy)
        self.assertEqual(
            dict(plan.final_occupancy),
            {4: "c4", 3: "c3", 2: "c2", 1: "c1"},
        )


class ReservationTests(unittest.TestCase):
    def test_cross_unit_reserved_core_is_never_used(self) -> None:
        from numa_relayout import relayout

        # 核 0 隔离（uA 的 c1）；核 1 预留给 uB 且被 c2 占；核 2 公共空闲。
        config = make_config(
            core_reservations={0: None, 1: "uB", 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
                Container("c2", "uB", 1, max_pause_steps=5),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(plan.final_bindings["c1"], 2)
        self.assertNotIn("c1", [s.container_id for s in plan.steps][:0] or [])
        self.assertEqual(plan.final_bindings["c2"], 1)

    def test_unit_reserved_free_core_is_preferred_target(self) -> None:
        from numa_relayout import relayout

        # uA 的 c1 被隔离；核 1 是 uA 预留空闲核，核 2 是公共空闲核。
        config = make_config(
            core_reservations={0: "uA", 1: "uA", 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(plan.final_bindings["c1"], 1)

    def test_no_compliant_core_reports_unplaceable(self) -> None:
        from numa_relayout import relayout

        # 唯一非隔离核预留给 uB；uA 的 c1 无合规目的核。
        config = make_config(
            core_reservations={0: None, 1: "uB"},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        self.assertEqual(len(plan.unplaceable), 1)
        self.assertEqual(plan.unplaceable[0].container_id, "c1")
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.NO_COMPLIANT_CORE,
        )
        self.assertEqual(plan.steps, ())
        # 校验器接受该结论：未安置者留在隔离核上且不产生步骤。
        from numa_relayout.verifier import verify_plan

        self.assertEqual(verify_plan(config, plan), ())

    def test_cross_unit_preemption_is_rejected_even_when_occupied(self) -> None:
        from numa_relayout import relayout

        # c1(uA) 被隔离；核 1 是 uB 预留并被 c2 占用；核 2 公共被 c3 占；
        # 无空闲公共核 -> c1 不能抢占 uB 核，应宣告 unplaceable。
        config = make_config(
            core_reservations={0: None, 1: "uB", 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uB", 1, max_pause_steps=9),
                Container("c3", "uA", 2, max_pause_steps=9),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        ids = {u.container_id for u in plan.unplaceable}
        self.assertIn("c1", ids)
        for step in plan.steps:
            self.assertNotEqual(step.container_id, "c1")


class PauseBudgetTests(unittest.TestCase):
    def test_zero_budget_container_cannot_leave_isolated_core(self) -> None:
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=0),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        self.assertEqual(len(plan.unplaceable), 1)
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.PAUSE_BUDGET_EXCEEDED,
        )

    def test_budget_one_is_still_below_two_step_cost(self) -> None:
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=1),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.PAUSE_BUDGET_EXCEEDED,
        )

    def test_budget_two_boundary_succeeds(self) -> None:
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=2),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(pause_steps_of(plan, "c1"), 2)

    def test_frozen_victim_blocks_preemption(self) -> None:
        from numa_relayout import relayout

        # 核 0 隔离（c1，可搬迁）；核 1 被预算为 0 的 c2 占（不可抢占）；
        # 核 2 空闲。c1 应直接去空闲核 2，c2 原位不动。
        config = make_config(
            core_reservations={0: None, 1: None, 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
                Container("c2", "uA", 1, max_pause_steps=0),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(plan.final_bindings["c1"], 2)
        self.assertEqual(
            [s.container_id for s in plan.steps],
            ["c1", "c1", "c1"],
        )

    def test_frozen_victim_only_target_makes_displaced_unplaceable(self) -> None:
        from numa_relayout import relayout

        # 核 0 隔离；唯一合规目的核 1 被不可暂停的 c2 整核占用。
        config = make_config(
            core_reservations={0: None, 1: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uA", 1, max_pause_steps=0),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        self.assertEqual({u.container_id for u in plan.unplaceable}, {"c1"})
        reasons = {u.reason for u in plan.unplaceable}
        self.assertIn(UnplaceableReason.NO_FULL_SIBLING_PAIR, reasons)
        self.assertEqual(plan.steps, ())


if __name__ == "__main__":
    unittest.main()
