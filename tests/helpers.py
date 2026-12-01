"""测试辅助：合成节点构造与逐步状态重放断言。"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from numa_relayout.model import (
    PAUSE_STEPS_PER_MOVE,
    Container,
    Core,
    NodeConfig,
    Step,
    StepKind,
)
from numa_relayout.planner import PlanResult
from numa_relayout.verifier import Violation, verify_plan


def make_cores(
    spec: Mapping[int, Optional[str]],
) -> List[Core]:
    """按 ``{核 id: 预留单元或 None}`` 生成核（线程固定为 2c、2c+1）。"""
    return [
        Core(core_id=cid, thread_a=2 * cid, thread_b=2 * cid + 1, reservation=res)
        for cid, res in sorted(spec.items())
    ]


def make_config(
    core_reservations: Mapping[int, Optional[str]],
    containers: Sequence[Container],
    isolated: Sequence[int] = (),
) -> NodeConfig:
    return NodeConfig(
        cores=make_cores(core_reservations),
        containers=list(containers),
        isolated_cores=frozenset(isolated),
    )


def assert_clean(
    testcase,
    config: NodeConfig,
    plan: PlanResult,
) -> None:
    """规划器结果必须通过独立校验器，且无 unplaceable。"""
    violations = verify_plan(config, plan)
    testcase.assertEqual(
        tuple(violations),
        (),
        msg="规划结果存在违例: "
        + "; ".join(f"[{v.code}] {v.message}" for v in violations),
    )
    testcase.assertEqual(plan.unplaceable, ())


def replay_checkpoint_invariants(
    config: NodeConfig, plan: PlanResult
) -> List[Tuple[Optional[int], Dict[str, FrozenSet[int]], Dict[str, bool]]]:
    """独立于校验器的第二套逐步重放，返回每个检查点的状态快照。

    每个快照为 (step_index, cpuset 表, 暂停表)，并就地断言：
    * cpuset 永远是完整兄弟线程对；
    * 任意两个可运行容器不共核。
    """
    cpuset: Dict[str, FrozenSet[int]] = {
        c.container_id: config.core(c.bound_core).threads
        for c in config.containers
    }
    paused: Dict[str, bool] = {
        c.container_id: False for c in config.containers
    }
    snapshots: List[Tuple[Optional[int], Dict[str, FrozenSet[int]], Dict[str, bool]]] = []

    def snapshot(idx: Optional[int]) -> None:
        # 整核对检查
        for cid, threads in cpuset.items():
            core_ids = {
                core.core_id
                for core in config.cores
                if core.threads == threads
            }
            assert len(core_ids) == 1, f"{cid} 的 cpuset 不是完整兄弟核对"
        # 可运行不共核检查
        seen: Dict[int, str] = {}
        for cid, threads in cpuset.items():
            if paused[cid]:
                continue
            for t in threads:
                assert t not in seen, f"线程 {t} 被两个可运行容器共用"
                seen[t] = cid
        snapshots.append((idx, dict(cpuset), dict(paused)))

    snapshot(None)
    for step in plan.steps:
        cid = step.container_id
        if step.kind is StepKind.PAUSE:
            paused[cid] = True
        elif step.kind is StepKind.SWITCH:
            cpuset[cid] = step.cpuset
        else:
            paused[cid] = False
        snapshot(step.step_index)
    return snapshots


def pause_steps_of(plan: PlanResult, cid: str) -> int:
    """统计容器在方案中处于暂停态的检查点数量。"""
    paused = False
    count = 0
    for step in plan.steps:
        if step.container_id != cid:
            continue
        if step.kind is StepKind.PAUSE:
            paused = True
        elif step.kind is StepKind.RESUME:
            paused = False
            continue
        if paused:
            count += 1
    return count


def step_kinds(plan: PlanResult, cid: str) -> List[StepKind]:
    return [s.kind for s in plan.steps if s.container_id == cid]


def with_steps(plan: PlanResult, steps: Sequence[Step]) -> PlanResult:
    """替换步骤序列（用于构造校验器负向用例）。"""
    return replace(plan, steps=tuple(steps))


def violation_codes(violations: Sequence[Violation]) -> List[str]:
    return sorted(v.code for v in violations)
