"""节点内 cpuset 重新布局规划器。

规划分两阶段：

1. **目的核分配（静态搜索）**：只为被隔离核驱逐的容器以及搬迁链上被
   抢占的容器分配目的核。仍满足要求的绑定原位保留，不产生任何步骤。
   搜索采用 MRV（候选核最少者优先）回溯；抢占另一个可暂停容器会把
   受害者级联加入待搬迁集合，环式等待直接剪枝。
2. **原子步骤生成**：每条搬迁边固定为
   PAUSE → SWITCH → RESUME，SWITCH 先把目的核兄弟线程加入 cpuset
   再释放旧核线程；边按依赖拓扑排序，保证受害者先搬走、抢占者后进入。

暂停预算：每次搬迁有 PAUSE 后、SWITCH 后两个暂停检查点，故
``max_pause_steps < PAUSE_STEPS_PER_MOVE`` 的容器不可被搬迁/抢占。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from numa_relayout.model import (
    PAUSE_STEPS_PER_MOVE,
    Container,
    NodeConfig,
    Step,
    StepKind,
    Unplaceable,
    UnplaceableReason,
)


@dataclass(frozen=True)
class PlanResult:
    """重新布局结果。"""

    #: 有序的逐步 CPU 集合变更。
    steps: Tuple[Step, ...]
    #: 无法安置的容器及原因。
    unplaceable: Tuple[Unplaceable, ...]
    #: 全部步骤执行完后的 容器 → 物理核 id 绑定（含原位保留者）。
    final_bindings: Mapping[str, int]
    #: 全部步骤执行完后的 物理核 id → 容器 id 占用表。
    final_occupancy: Mapping[int, str]
    #: 被标记为隔离的核集合。
    isolated_cores: FrozenSet[int]

    @property
    def all_displaced_resolved(self) -> bool:
        return not self.unplaceable


def relayout(config: NodeConfig) -> PlanResult:
    """根据 :class:`NodeConfig` 计算重新布局方案。"""
    return _Planner(config).run()


class _Planner:
    def __init__(self, config: NodeConfig) -> None:
        self.cfg = config
        self.initial_occupancy: Dict[int, str] = {
            c.bound_core: c.container_id for c in config.containers
        }
        self.displaced: List[Container] = [
            c
            for c in config.containers
            if c.bound_core in config.isolated_cores
        ]
        self.unplaceable: List[Unplaceable] = []
        # cid -> 目的核 id
        self.assignment: Dict[str, int] = {}

    # ------------------------------------------------------------------ 规则
    def _movable(self, cont: Container) -> bool:
        return cont.max_pause_steps >= PAUSE_STEPS_PER_MOVE

    def _reservation_allows(self, cont: Container, core_id: int) -> bool:
        """预留归属检查：公共池或本单元预留核才合规。"""
        reservation = self.cfg.core(core_id).reservation
        return reservation is None or reservation == cont.unit

    def _eligible_targets(self, cont: Container) -> List[int]:
        """容器可作为目的核的核：非隔离、归属合规、排除自身旧核。"""
        out: List[int] = []
        for core in self.cfg.cores:
            if core.core_id in self.cfg.isolated_cores:
                continue
            if core.core_id == cont.bound_core:
                continue
            if not self._reservation_allows(cont, core.core_id):
                continue
            out.append(core.core_id)
        return out

    def _can_preempt(self, occupant: Optional[Container]) -> bool:
        """抢占须遵守声明的预留归属与受害者暂停预算。"""
        if occupant is None:
            return True  # 空核，无人可抢占
        return self._movable(occupant)

    # ------------------------------------------------------------- 前置分类
    def _prefilter(self) -> Set[str]:
        """筛出根本无法搬迁的被驱逐容器，返回进入搜索的 cid 集合。"""
        pending: Set[str] = set()
        for cont in self.displaced:
            if not self._movable(cont):
                self.unplaceable.append(
                    Unplaceable(
                        cont.container_id,
                        UnplaceableReason.PAUSE_BUDGET_EXCEEDED,
                        f"暂停预算 {cont.max_pause_steps} 小于一次搬迁所需 "
                        f"{PAUSE_STEPS_PER_MOVE} 步，无法离开隔离核 "
                        f"{cont.bound_core}",
                    )
                )
                continue
            targets = self._eligible_targets(cont)
            if not targets:
                self.unplaceable.append(
                    Unplaceable(
                        cont.container_id,
                        UnplaceableReason.NO_COMPLIANT_CORE,
                        f"单元 {cont.unit} 在隔离核 {cont.bound_core} 之外"
                        "没有任何归属合规的完整核",
                    )
                )
                continue
            pending.add(cont.container_id)
        return pending

    # ------------------------------------------------------------- 回溯搜索
    def _candidate_targets(
        self,
        cont: Container,
        pending: FrozenSet[str],
        claimed: Mapping[int, str],
    ) -> List[Tuple[int, Optional[str]]]:
        """返回 (目的核, 被抢占容器 cid 或 None) 列表，附带静态剪枝。"""
        result: List[Tuple[int, Optional[str]]] = []
        for core_id in self._eligible_targets(cont):
            if core_id in claimed:
                continue  # 已在本次搜索中分配为他人目的核
            occupant_id = self.initial_occupancy.get(core_id)
            if occupant_id is None:
                result.append((core_id, None))
                continue
            occupant = self.cfg.container(occupant_id)
            if not self._can_preempt(occupant):
                continue  # 受害者暂停预算不足，禁止抢占
            if occupant_id in pending:
                # 环式等待剪枝：victim 已在等待链上且最终会等到 cont。
                if self._blocks_path(occupant_id, cont.container_id, pending):
                    continue
                result.append((core_id, occupant_id))
            else:
                # 尚未级联进来的原位容器，抢占后成为新的待搬迁者。
                result.append((core_id, occupant_id))
        return result

    def _blocks_path(
        self, start_cid: str, target_cid: str, pending: FrozenSet[str]
    ) -> bool:
        """沿 assignment 依赖链判断 start 是否（传递地）等待 target。"""
        seen: Set[str] = set()
        cur = start_cid
        while cur in pending and cur in self.assignment and cur not in seen:
            seen.add(cur)
            nxt = self.initial_occupancy.get(self.assignment[cur])
            if nxt is None:
                return False
            if nxt == target_cid:
                return True
            cur = nxt
        return False

    def _search(self, pending: FrozenSet[str], claimed: Dict[int, str]) -> bool:
        if not pending:
            return True
        # MRV：候选目的核最少的待搬迁容器先决策。
        def mrv_key(cid: str) -> Tuple[int, str]:
            cont = self.cfg.container(cid)
            return (
                len(self._candidate_targets(cont, pending, claimed)),
                cid,
            )

        current = min(pending, key=mrv_key)
        cont = self.cfg.container(current)
        for core_id, victim in self._candidate_targets(cont, pending, claimed):
            self.assignment[current] = core_id
            claimed[core_id] = current
            next_pending = set(pending)
            next_pending.discard(current)
            if victim is not None and victim not in self.assignment:
                next_pending.add(victim)
            if self._search(frozenset(next_pending), claimed):
                return True
            del claimed[core_id]
            del self.assignment[current]
        return False

    # ------------------------------------------------------------- 失败归因
    def _classify_unassigned(self, cids: Sequence[str]) -> None:
        pending_set = set(cids)
        for cid in cids:
            cont = self.cfg.container(cid)
            targets = self._eligible_targets(cont)
            if not targets:
                reason = UnplaceableReason.NO_COMPLIANT_CORE
                detail = (
                    f"单元 {cont.unit} 无归属合规的非隔离目的核"
                )
            elif all(
                self._blocked_without_pair(t, pending_set) for t in targets
            ):
                reason = UnplaceableReason.NO_FULL_SIBLING_PAIR
                detail = (
                    "剩余合规线程都无法凑成完整兄弟核对：合规核均被不可"
                    "抢占的运行容器整核占用"
                )
            else:
                reason = UnplaceableReason.PREEMPTION_CYCLE
                detail = (
                    "可用目的核被其它等待搬迁的容器环式占用，抢占链无法线性化"
                )
            self.unplaceable.append(Unplaceable(cid, reason, detail))

    def _blocked_without_pair(self, core_id: int, pending_set: Set[str]) -> bool:
        occupant_id = self.initial_occupancy.get(core_id)
        if occupant_id is None:
            return False  # 空核本身就是完整兄弟对
        if occupant_id in pending_set:
            return False  # 理论上可经抢占释放，交给环/容量判定
        occupant = self.cfg.container(occupant_id)
        return not self._can_preempt(occupant)

    # ------------------------------------------------------------- 步骤生成
    def _build_steps(self) -> Tuple[Tuple[Step, ...], Dict[str, int]]:
        # 依赖边：cid 搬到 dest，若 dest 上有 occupant，则 occupant 先动。
        edges: List[Tuple[str, str]] = []
        for cid, dest in self.assignment.items():
            occupant = self.initial_occupancy.get(dest)
            if occupant is not None and occupant != cid:
                edges.append((occupant, cid))  # occupant -> cid

        indeg: Dict[str, int] = defaultdict(int)
        adj: Dict[str, List[str]] = defaultdict(list)
        nodes: Set[str] = set(self.assignment)
        for src, dst in edges:
            indeg[dst] += 1
            adj[src].append(dst)
            nodes.add(src)
            nodes.add(dst)
        ready = sorted(cid for cid in nodes if indeg[cid] == 0)
        order: List[str] = []
        while ready:
            cid = ready.pop(0)
            order.append(cid)
            for nxt in sorted(adj[cid]):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    ready.append(nxt)
            ready.sort()
        if len(order) != len(nodes):
            # 搜索阶段已剪枝，理论上不可达；保留防御性报错。
            raise RuntimeError("内部错误：抢占依赖存在环，无法生成步骤序列")

        steps: List[Step] = []
        bindings: Dict[str, int] = {
            c.container_id: c.bound_core for c in self.cfg.containers
        }
        for cid in order:
            cont = self.cfg.container(cid)
            old_core = bindings[cid]
            new_core = self.assignment[cid]
            old_threads = self.cfg.core(old_core).threads
            new_threads = self.cfg.core(new_core).threads
            idx = len(steps)
            steps.append(
                Step(idx, StepKind.PAUSE, cid, frozenset(old_threads))
            )
            steps.append(
                Step(
                    idx + 1,
                    StepKind.SWITCH,
                    cid,
                    frozenset(new_threads),
                    acquired_core=new_core,
                    released_core=old_core,
                )
            )
            steps.append(
                Step(
                    idx + 2,
                    StepKind.RESUME,
                    cid,
                    frozenset(new_threads),
                )
            )
            bindings[cid] = new_core
        return tuple(steps), bindings

    # ------------------------------------------------------------------- 入口
    def run(self) -> PlanResult:
        pending = self._prefilter()
        # 不可搬迁容器占用的核不会释放（它们留在隔离核上等待外部处置），
        # 搜索的初始占用表保持 initial_occupancy 即可自然体现不可抢占。
        claimed: Dict[int, str] = {}
        ok = self._search(frozenset(pending), claimed)

        if not ok:
            # 搜索失败时 assignment/claimed 已回溯干净；
            # 对所有进入搜索但未获目的核的容器做归因。
            unresolved = sorted(pending)
            self._classify_unassigned(unresolved)
            # 未产生任何搬迁：所有容器保持初始绑定（含留在隔离核上的
            # unplaceable 容器，校验器要求它们被显式宣告）。
            final_bindings = {
                c.container_id: c.bound_core for c in self.cfg.containers
            }
            final_occupancy = dict(self.initial_occupancy)
            return PlanResult(
                steps=(),
                unplaceable=tuple(self.unplaceable),
                final_bindings=final_bindings,
                final_occupancy=final_occupancy,
                isolated_cores=self.cfg.isolated_cores,
            )

        steps, final_bindings = self._build_steps()
        final_occupancy: Dict[int, str] = {}
        for cid, core_id in final_bindings.items():
            final_occupancy[core_id] = cid
        return PlanResult(
            steps=steps,
            unplaceable=tuple(self.unplaceable),
            final_bindings=final_bindings,
            final_occupancy=final_occupancy,
            isolated_cores=self.cfg.isolated_cores,
        )
