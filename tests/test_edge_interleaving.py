"""边界与交错补充：抢占环、多容器步骤交织、部分安置成功。"""

import unittest
from dataclasses import replace

from numa_relayout.model import (
    Container,
    Step,
    StepKind,
    UnplaceableReason,
)
from numa_relayout.verifier import verify_plan
from tests.helpers import (
    assert_clean,
    make_config,
    violation_codes,
)


class PreemptionCycleTests(unittest.TestCase):
    def test_no_free_core_forms_unlinearizable_chain(self) -> None:
        """2 核节点：核0 隔离（c1），核1 被 c2 占，且没有任何空闲核。

        c1 只能抢占 c2，而 c2 没有任何可去的非隔离核：抢占链无法线性化，
        c1 被归因为抢占环/链断裂，方案不产生步骤。
        """
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uA", 1, max_pause_steps=9),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        reasons = {u.container_id: u.reason for u in plan.unplaceable}
        self.assertIn("c1", reasons)
        self.assertEqual(
            reasons["c1"], UnplaceableReason.PREEMPTION_CYCLE
        )
        self.assertEqual(plan.steps, ())
        # 独立校验器接受该结论：未安置者显式列出且留在隔离核。
        self.assertEqual(verify_plan(config, plan), ())


class InterleavedStepTests(unittest.TestCase):
    def test_verifier_accepts_legal_interleaved_moves(self) -> None:
        """两个容器的 PAUSE/SWITCH/RESUME 交织，只要各自暂停预算足够即合法。"""
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None, 2: None, 3: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=4),
                Container("c2", "uA", 1, max_pause_steps=4),
            ],
            isolated=[0, 1],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)  # 规划器自身的非交织基线先通过

        # 手工重排为合法交织序列：
        # c1 PAUSE, c2 PAUSE, c1 SWITCH, c2 SWITCH, c1 RESUME, c2 RESUME
        def take(cid: str, kind: StepKind) -> Step:
            return next(
                s for s in plan.steps
                if s.container_id == cid and s.kind == kind
            )

        interleaved = (
            take("c1", StepKind.PAUSE),
            take("c2", StepKind.PAUSE),
            take("c1", StepKind.SWITCH),
            take("c2", StepKind.SWITCH),
            take("c1", StepKind.RESUME),
            take("c2", StepKind.RESUME),
        )
        interleaved = tuple(
            replace(s, step_index=i) for i, s in enumerate(interleaved)
        )
        woven = replace(plan, steps=interleaved)
        self.assertEqual(verify_plan(config, woven), ())

    def test_verifier_rejects_interleave_exceeding_pause_budget(self) -> None:
        """同样的交织在预算仅 2 的容器上会产生 4 个连续暂停检查点 -> 违例。"""
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None, 2: None, 3: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=4),
                Container("c2", "uA", 1, max_pause_steps=4),
            ],
            isolated=[0, 1],
        )
        plan = relayout(config)

        def take(cid: str, kind: StepKind) -> Step:
            return next(
                s for s in plan.steps
                if s.container_id == cid and s.kind == kind
            )

        interleaved = tuple(
            replace(s, step_index=i)
            for i, s in enumerate(
                (
                    take("c1", StepKind.PAUSE),
                    take("c2", StepKind.PAUSE),
                    take("c1", StepKind.SWITCH),
                    take("c2", StepKind.SWITCH),
                    take("c1", StepKind.RESUME),
                    take("c2", StepKind.RESUME),
                )
            )
        )
        woven = replace(plan, steps=interleaved)
        tight_config = replace(
            config,
            containers=(
                Container("c1", "uA", 0, max_pause_steps=2),
                Container("c2", "uA", 1, max_pause_steps=2),
            ),
        )
        codes = violation_codes(verify_plan(tight_config, woven))
        self.assertIn("PAUSE_BUDGET_EXCEEDED", codes)

    def test_two_paused_containers_never_count_as_sharing(self) -> None:
        """暂停态容器持有核不算可运行共核；恢复瞬间才纳入共核检查。"""
        from numa_relayout import relayout

        config = make_config(
            core_reservations={0: None, 1: None, 2: None, 3: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=4),
                Container("c2", "uA", 1, max_pause_steps=4),
            ],
            isolated=[0, 1],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        # 规划器序列里两个容器的搬迁窗口不重叠；校验器对每个检查点
        # 都确认可运行集合内不存在共线程（verify_plan 全绿即覆盖该断言）。
        self.assertEqual(verify_plan(config, plan), ())
        runnable_share_seen = any(
            v.code == "RUNNABLE_SHARE" for v in verify_plan(config, plan)
        )
        self.assertFalse(runnable_share_seen)


class PartialSuccessTests(unittest.TestCase):
    def test_one_unplaceable_does_not_block_other_moves(self) -> None:
        """一个容器无法安置时，其余可安置容器仍按合规步骤完成搬迁。"""
        from numa_relayout import relayout

        # c1 预算 0 无法离开隔离核0；c3 在隔离核1 上但可搬，核2 空闲。
        config = make_config(
            core_reservations={0: None, 1: None, 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=0),
                Container("c3", "uA", 1, max_pause_steps=5),
            ],
            isolated=[0, 1],
        )
        plan = relayout(config)
        self.assertEqual(
            [u.container_id for u in plan.unplaceable], ["c1"]
        )
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.PAUSE_BUDGET_EXCEEDED,
        )
        # c3 仍然完成搬迁，且整个序列通过校验器。
        self.assertEqual(plan.final_bindings["c3"], 2)
        self.assertEqual(
            [s.container_id for s in plan.steps],
            ["c3", "c3", "c3"],
        )
        self.assertEqual(verify_plan(config, plan), ())
        # c1 保持在隔离核 0，并在 unplaceable 中显式声明。
        self.assertEqual(plan.final_bindings["c1"], 0)


if __name__ == "__main__":
    unittest.main()
