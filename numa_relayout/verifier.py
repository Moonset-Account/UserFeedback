"""逐步重放校验器。

与规划器相互独立：校验器不相信规划结果的任何结论，而是从输入的初始
绑定开始逐条重放 :class:`~numa_relayout.model.Step`，在每个检查点
（初始态及每一步之后）复核以下不变量：

1. 每个容器的 cpuset 始终是某个已知物理核的**完整兄弟线程对**
   （整核绑定，半个核不合法）。
2. 没有两个**可运行**容器在任一检查点共用同一核/同一硬件线程。
3. SWITCH 严格遵守先取得后释放：目的核线程此刻不被任何其它容器
   （含暂停态）持有，且同一步内旧核线程被释放。
4. 每一步使用的核都满足声明的预留归属（公共池或本单元预留），
   且任何步骤都不会把容器放到隔离核上。
5. 容器连续处于暂停态的检查点步数不超过其 ``max_pause_steps``。
6. 步骤序列对每次搬迁构成完整的 PAUSE→SWITCH→RESUME。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

from numa_relayout.model import (
    NodeConfig,
    Step,
    StepKind,
)
from numa_relayout.planner import PlanResult


@dataclass(frozen=True)
class Violation:
    """一条不变量违例。"""

    code: str
    message: str
    step_index: Optional[int] = None


def verify_plan(config: NodeConfig, plan: PlanResult) -> Tuple[Violation, ...]:
    """重放 ``plan`` 并返回全部违例；空元组表示方案逐步合规。"""
    verifier = _Verifier(config, plan)
    return tuple(verifier.run())


class _Verifier:
    def __init__(self, config: NodeConfig, plan: PlanResult) -> None:
        self.cfg = config
        self.plan = plan
        self.violations: List[Violation] = []

        # 重放状态
        self.cpuset: Dict[str, FrozenSet[int]] = {}
        self.paused: Dict[str, bool] = {}
        # 每个容器当前连续暂停检查点计数
        self.pause_run: Dict[str, int] = {}
        # 搬迁阶段机：None / "paused" / "switched"
        self.phase: Dict[str, Optional[str]] = {
            c.container_id: None for c in config.containers
        }

        for cont in config.containers:
            threads = config.core(cont.bound_core).threads
            self.cpuset[cont.container_id] = threads
            self.paused[cont.container_id] = False
            self.pause_run[cont.container_id] = 0

    # ------------------------------------------------------------------ 工具
    def _fail(self, code: str, message: str, step_index: Optional[int]) -> None:
        self.violations.append(Violation(code, message, step_index))

    def _core_of_threads(self, threads: FrozenSet[int]) -> Optional[int]:
        for core in self.cfg.cores:
            if core.threads == threads:
                return core.core_id
        return None

    def _checkpoint(self, step_index: Optional[int]) -> None:
        """检查点不变量：整核、可运行不共核、归属、暂停预算。"""
        thread_owner: Dict[int, str] = {}
        for cont in self.cfg.containers:
            cid = cont.container_id
            threads = self.cpuset[cid]
            core_id = self._core_of_threads(threads)
            if core_id is None:
                self._fail(
                    "HALF_OR_UNKNOWN_CORE",
                    f"容器 {cid!r} 的 cpuset {sorted(threads)} 不是任何已知"
                    "物理核的完整兄弟线程对",
                    step_index,
                )
                continue
            core = self.cfg.core(core_id)
            # 不变量 4：预留归属（隔离核上的未安置容器属例外，见终态检查）。
            if core.reservation is not None and core.reservation != cont.unit:
                self._fail(
                    "RESERVATION_MISMATCH",
                    f"容器 {cid!r}（单元 {cont.unit}）占用他单元预留核 "
                    f"{core_id}（归属 {core.reservation}）",
                    step_index,
                )
            # 不变量 2：可运行容器不得共线程。
            if not self.paused[cid]:
                for t in threads:
                    holder = thread_owner.get(t)
                    if holder is not None:
                        self._fail(
                            "RUNNABLE_SHARE",
                            f"可运行容器 {holder!r} 与 {cid!r} 在检查点共用"
                            f"硬件线程 {t}（核 {core_id}）",
                            step_index,
                        )
                    else:
                        thread_owner[t] = cid
            # 不变量 5：暂停预算。
            if self.paused[cid]:
                self.pause_run[cid] += 1
                if self.pause_run[cid] > cont.max_pause_steps:
                    self._fail(
                        "PAUSE_BUDGET_EXCEEDED",
                        f"容器 {cid!r} 已连续暂停 {self.pause_run[cid]} 步，"
                        f"超过声明上限 {cont.max_pause_steps}",
                        step_index,
                    )
            else:
                self.pause_run[cid] = 0

    # ------------------------------------------------------------------ 重放
    def run(self) -> List[Violation]:
        unplaceable_ids = frozenset(u.container_id for u in self.plan.unplaceable)
        known_ids = {c.container_id for c in self.cfg.containers}
        for u in self.plan.unplaceable:
            if u.container_id not in known_ids:
                self._fail(
                    "UNKNOWN_UNPLACEABLE",
                    f"unplaceable 引用了未知容器 {u.container_id!r}",
                    None,
                )

        self._checkpoint(None)  # 初始态检查点

        for step in self.plan.steps:
            self._apply(step, unplaceable_ids)
            self._checkpoint(step.step_index)

        self._check_final(unplaceable_ids)
        self._check_step_sequence()
        return self.violations

    def _apply(self, step: Step, unplaceable_ids: FrozenSet[str]) -> None:
        cid = step.container_id
        if cid not in self.cpuset:
            self._fail(
                "UNKNOWN_CONTAINER",
                f"步骤 {step.step_index} 引用未知容器 {cid!r}",
                step.step_index,
            )
            return
        if cid in unplaceable_ids:
            self._fail(
                "UNPLACEABLE_MOVED",
                f"已宣告无法安置的容器 {cid!r} 不应再产生搬迁步骤",
                step.step_index,
            )
        cont = self.cfg.container(cid)

        if step.kind is StepKind.PAUSE:
            if self.phase[cid] is not None:
                self._fail(
                    "BAD_PHASE",
                    f"容器 {cid!r} 在未完成上一次搬迁时再次 PAUSE",
                    step.step_index,
                )
            if step.cpuset != self.cpuset[cid]:
                self._fail(
                    "PAUSE_CHANGED_CPUSET",
                    f"容器 {cid!r} 的 PAUSE 不应改变 cpuset",
                    step.step_index,
                )
            self.paused[cid] = True
            self.phase[cid] = "paused"

        elif step.kind is StepKind.SWITCH:
            if self.phase[cid] != "paused":
                self._fail(
                    "SWITCH_WITHOUT_PAUSE",
                    f"容器 {cid!r} 的 SWITCH 前缺少 PAUSE",
                    step.step_index,
                )
            old = self.cpuset[cid]
            new = step.cpuset
            dest_core = self._core_of_threads(new)
            if dest_core is None:
                self._fail(
                    "HALF_OR_UNKNOWN_CORE",
                    f"容器 {cid!r} SWITCH 的目的 cpuset {sorted(new)} "
                    "不是完整兄弟线程对",
                    step.step_index,
                )
            else:
                if step.acquired_core != dest_core:
                    self._fail(
                        "BAD_STEP_METADATA",
                        f"容器 {cid!r} SWITCH 元数据 acquired_core="
                        f"{step.acquired_core} 与实际 cpuset 核 {dest_core} 不符",
                        step.step_index,
                    )
                released_core = self._core_of_threads(old)
                if step.released_core != released_core:
                    self._fail(
                        "BAD_STEP_METADATA",
                        f"容器 {cid!r} SWITCH 元数据 released_core="
                        f"{step.released_core} 与旧核 {released_core} 不符",
                        step.step_index,
                    )
                if dest_core in self.cfg.isolated_cores:
                    self._fail(
                        "MOVE_ONTO_ISOLATED",
                        f"容器 {cid!r} 被 SWITCH 到隔离核 {dest_core}",
                        step.step_index,
                    )
                dest = self.cfg.core(dest_core)
                if (
                    dest.reservation is not None
                    and dest.reservation != cont.unit
                ):
                    self._fail(
                        "RESERVATION_MISMATCH",
                        f"容器 {cid!r} 抢占他单元预留核 {dest_core}",
                        step.step_index,
                    )
                # 不变量 3：先取得后释放——目的线程此刻不得被任何人持有。
                holders = {
                    other
                    for other in self.cpuset
                    if other != cid and self.cpuset[other] & new
                }
                if holders:
                    self._fail(
                        "ACQUIRE_WHILE_HELD",
                        f"容器 {cid!r} 取得目的核 {dest_core} 时，其线程仍被 "
                        f"{sorted(holders)} 持有，违反先取得后释放",
                        step.step_index,
                    )
                if old != new and old & new:
                    self._fail(
                        "PARTIAL_CORE_SWITCH",
                        f"容器 {cid!r} 的 SWITCH 混用了两个核的线程",
                        step.step_index,
                    )
            self.cpuset[cid] = frozenset(new)
            self.phase[cid] = "switched"

        elif step.kind is StepKind.RESUME:
            if self.phase[cid] != "switched":
                self._fail(
                    "RESUME_WITHOUT_SWITCH",
                    f"容器 {cid!r} 的 RESUME 前缺少 SWITCH",
                    step.step_index,
                )
            if step.cpuset != self.cpuset[cid]:
                self._fail(
                    "RESUME_CHANGED_CPUSET",
                    f"容器 {cid!r} 的 RESUME 不应再次改变 cpuset",
                    step.step_index,
                )
            self.paused[cid] = False
            self.phase[cid] = None

        else:  # pragma: no cover - 枚举已穷尽
            self._fail(
                "UNKNOWN_STEP_KIND",
                f"未知步骤类型 {step.kind!r}",
                step.step_index,
            )

    # ------------------------------------------------------------- 终态/序列
    def _check_final(self, unplaceable_ids: FrozenSet[str]) -> None:
        # 终态不得有遗留暂停。
        for cid, is_paused in self.paused.items():
            if is_paused:
                self._fail(
                    "LEFT_PAUSED",
                    f"容器 {cid!r} 在方案结束时仍处于暂停态",
                    None,
                )
        # 终态绑定须与 plan 声明一致；隔离核上只允许留下 unplaceable 容器。
        for cont in self.cfg.containers:
            cid = cont.container_id
            actual_core = self._core_of_threads(self.cpuset[cid])
            declared = self.plan.final_bindings.get(cid)
            if declared != actual_core:
                self._fail(
                    "FINAL_BINDING_MISMATCH",
                    f"容器 {cid!r} 重放终态核 {actual_core} 与声明终态 "
                    f"{declared} 不一致",
                    None,
                )
            if (
                actual_core in self.cfg.isolated_cores
                and cid not in unplaceable_ids
            ):
                self._fail(
                    "RUNNABLE_ON_ISOLATED_CORE",
                    f"可安置容器 {cid!r} 终态仍留在隔离核 {actual_core}",
                    None,
                )
        # 隔离驱逐目标全覆盖：每个被驱逐容器要么有搬迁步骤，要么 unplaceable。
        moved = {s.container_id for s in self.plan.steps}
        for cont in self.cfg.containers:
            if (
                cont.bound_core in self.cfg.isolated_cores
                and cont.container_id not in unplaceable_ids
                and cont.container_id not in moved
            ):
                self._fail(
                    "DISPLACED_NOT_HANDLED",
                    f"被隔离核 {cont.bound_core} 驱逐的容器 "
                    f"{cont.container_id!r} 既未搬迁也未宣告 unplaceable",
                    None,
                )
        # 终态占用表自洽。
        occupancy: Dict[int, str] = {}
        for cid, threads in self.cpuset.items():
            core_id = self._core_of_threads(threads)
            if core_id is None:
                continue
            if core_id in occupancy:
                self._fail(
                    "FINAL_DOUBLE_OCCUPANCY",
                    f"核 {core_id} 终态被 {occupancy[core_id]!r} 与 "
                    f"{cid!r} 同时占用",
                    None,
                )
            occupancy[core_id] = cid
        if occupancy != dict(self.plan.final_occupancy):
            self._fail(
                "FINAL_OCCUPANCY_MISMATCH",
                f"重放占用表 {occupancy} 与声明 "
                f"{dict(self.plan.final_occupancy)} 不符",
                None,
            )

    def _check_step_sequence(self) -> None:
        # step_index 连续；每个容器的步骤构成完整 PAUSE/SWITCH/RESUME 三元组。
        for i, step in enumerate(self.plan.steps):
            if step.step_index != i:
                self._fail(
                    "NON_CONTIGUOUS_INDEX",
                    f"步骤下标 {step.step_index} 与位置 {i} 不一致",
                    step.step_index,
                )
        per_container: Dict[str, List[StepKind]] = {}
        for step in self.plan.steps:
            per_container.setdefault(step.container_id, []).append(step.kind)
        for cid, kinds in per_container.items():
            triples = [kinds[i : i + 3] for i in range(0, len(kinds), 3)]
            for triple in triples:
                if triple != [StepKind.PAUSE, StepKind.SWITCH, StepKind.RESUME]:
                    self._fail(
                        "BAD_MOVE_TRIPLE",
                        f"容器 {cid!r} 的步骤不构成 PAUSE→SWITCH→RESUME: "
                        f"{[k.value for k in triple]}",
                        None,
                    )
