"""校验器负向测试：手工篡改规划结果，确认独立重放能抓到各类违例。"""

import unittest
from dataclasses import replace

import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests 目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 工作区根

from numa_relayout.model import (
    Container,
    NodeConfig,
    Step,
    StepKind,
)
from numa_relayout.verifier import verify_plan
from tests.helpers import make_config, violation_codes


def _base_config() -> NodeConfig:
    # c1 在隔离核 0，合法搬迁目的核 1；c2 占核 2。
    return make_config(
        core_reservations={0: None, 1: None, 2: None},
        containers=[
            Container("c1", "uA", 0, max_pause_steps=5),
            Container("c2", "uA", 2, max_pause_steps=5),
        ],
        isolated=[0],
    )


def _valid_steps():
    return [
        Step(0, StepKind.PAUSE, "c1", frozenset({0, 1})),
        Step(
            1,
            StepKind.SWITCH,
            "c1",
            frozenset({2, 3}),
            acquired_core=1,
            released_core=0,
        ),
        Step(2, StepKind.RESUME, "c1", frozenset({2, 3})),
    ]


def _valid_plan(config: NodeConfig):
    from numa_relayout import relayout

    return relayout(config)


class VerifierNegativeTests(unittest.TestCase):
    def test_runnable_share_is_detected(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        # 删掉 PAUSE：SWITCH 时 c1 仍是可运行态，而构造一个与 c2 共核的
        # 非法序列（c1 直接切到 c2 占用的核 2），且无 PAUSE 前置。
        bad_steps = [
            Step(
                0,
                StepKind.SWITCH,
                "c1",
                frozenset({4, 5}),
                acquired_core=2,
                released_core=0,
            ),
            Step(1, StepKind.RESUME, "c1", frozenset({4, 5})),
        ]
        bad_plan = replace(
            plan,
            steps=tuple(bad_steps),
            final_bindings={"c1": 2, "c2": 2},
            final_occupancy={2: "c1"},
        )
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("RUNNABLE_SHARE", codes)
        self.assertIn("SWITCH_WITHOUT_PAUSE", codes)
        self.assertIn("FINAL_OCCUPANCY_MISMATCH", codes)

    def test_acquire_while_held_violates_acquire_before_release(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        # c1 试图 SWITCH 到仍被 c2 持有的核 2（线程 4,5）。
        bad_steps = [
            Step(0, StepKind.PAUSE, "c1", frozenset({0, 1})),
            Step(
                1,
                StepKind.SWITCH,
                "c1",
                frozenset({4, 5}),
                acquired_core=2,
                released_core=0,
            ),
            Step(2, StepKind.RESUME, "c1", frozenset({4, 5})),
        ]
        bad_plan = replace(
            plan,
            steps=tuple(bad_steps),
            final_bindings={"c1": 2, "c2": 2},
            final_occupancy={2: "c1"},
        )
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("ACQUIRE_WHILE_HELD", codes)

    def test_half_core_cpuset_is_rejected(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        bad_steps = [
            Step(0, StepKind.PAUSE, "c1", frozenset({0, 1})),
            Step(
                1,
                StepKind.SWITCH,
                "c1",
                frozenset({2}),  # 只绑半个核
                acquired_core=None,
                released_core=0,
            ),
            Step(2, StepKind.RESUME, "c1", frozenset({2})),
        ]
        bad_plan = replace(
            plan,
            steps=tuple(bad_steps),
            final_bindings={"c1": -1, "c2": 2},
            final_occupancy={2: "c2"},
        )
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("HALF_OR_UNKNOWN_CORE", codes)

    def test_reservation_mismatch_is_detected(self) -> None:
        config = make_config(
            core_reservations={0: None, 1: "uB", 2: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=5),
                Container("c2", "uB", 1, max_pause_steps=5),
            ],
            isolated=[0],
        )
        plan = _valid_plan(config)  # 规划器本身不会产出这种方案
        bad_steps = [
            Step(0, StepKind.PAUSE, "c1", frozenset({0, 1})),
            Step(
                1,
                StepKind.SWITCH,
                "c1",
                frozenset({2, 3}),  # 核 1 是 uB 预留
                acquired_core=1,
                released_core=0,
            ),
            Step(2, StepKind.RESUME, "c1", frozenset({2, 3})),
        ]
        bad_plan = replace(
            plan,
            steps=tuple(bad_steps),
            final_bindings={"c1": 1, "c2": 1},
            final_occupancy={1: "c1"},
        )
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("RESERVATION_MISMATCH", codes)
        self.assertIn("ACQUIRE_WHILE_HELD", codes)

    def test_move_onto_isolated_core_is_detected(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        # 非法地把 c1 切回隔离核 0（cpuset 不变），序列仍带 PAUSE/SWITCH。
        bad_steps = [
            Step(0, StepKind.PAUSE, "c1", frozenset({0, 1})),
            Step(
                1,
                StepKind.SWITCH,
                "c1",
                frozenset({0, 1}),
                acquired_core=0,
                released_core=0,
            ),
            Step(2, StepKind.RESUME, "c1", frozenset({0, 1})),
        ]
        bad_plan = replace(
            plan,
            steps=tuple(bad_steps),
            final_bindings={"c1": 0, "c2": 2},
            final_occupancy={0: "c1", 2: "c2"},
        )
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("MOVE_ONTO_ISOLATED", codes)
        self.assertIn("RUNNABLE_ON_ISOLATED_CORE", codes)

    def test_pause_budget_overflow_is_detected(self) -> None:
        # 先在预算充足的配置上取得合法三步序列，再把预算下调到 1，
        # 模拟外部提交的超预算方案：规划器自己永远不会产出这种结果。
        config = _base_config()
        plan = _valid_plan(config)
        tight_config = replace(
            config,
            containers=(
                Container("c1", "uA", 0, max_pause_steps=1),
                Container("c2", "uA", 2, max_pause_steps=5),
            ),
        )
        codes = violation_codes(verify_plan(tight_config, plan))
        self.assertIn("PAUSE_BUDGET_EXCEEDED", codes)

    def test_broken_move_triple_is_detected(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        bad_steps = list(plan.steps)
        bad_steps[1] = replace(bad_steps[1], kind=StepKind.RESUME)
        bad_plan = replace(plan, steps=tuple(bad_steps))
        codes = violation_codes(verify_plan(config, bad_plan))
        self.assertIn("BAD_MOVE_TRIPLE", codes)

    def test_valid_plan_passes(self) -> None:
        config = _base_config()
        plan = _valid_plan(config)
        self.assertEqual(verify_plan(config, plan), ())


if __name__ == "__main__":
    unittest.main()
