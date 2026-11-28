"""核对引擎：能力语义比对、继承/清除追踪与模式切换分析。"""

from __future__ import annotations

import sys
from typing import Optional

from .models import (
    ArchitectureSpec,
    AuditReport,
    CapabilityState,
    ExcessFinding,
    GrantKind,
    GrantOrigin,
    Package,
    PendingItem,
    PendingKind,
    ReconfirmFinding,
    RemovalFinding,
    ServiceAudit,
    StaleAncestorFinding,
    SwitchReport,
)

sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))


class Reconciler:
    """对 :class:`~capaudit.models.Package` 执行发布审核核对。"""

    def __init__(self, package: Package):
        self.package = package

    # ------------------------------------------------------------------
    # 跨架构语义识别
    # ------------------------------------------------------------------
    def number_collisions(
        self,
    ) -> tuple[tuple[int, tuple[tuple[str, str], ...]], ...]:
        """找出在不同架构下含义不同的裸编号。

        返回 ``(编号, ((架构, 语义名), ...))`` 的有序元组；只收录同一编号
        映射到两个及以上不同语义名的情况。裸编号相同但语义不同的能力
        在任何比较中都不等价。
        """
        seen: dict[int, dict[str, str]] = {}
        for arch_name, spec in self.package.architectures.items():
            for number, semantic in spec.capability_map.items():
                seen.setdefault(number, {})[arch_name] = semantic
        collisions: list[tuple[int, tuple[tuple[str, str], ...]]] = []
        for number in sorted(seen):
            entries = seen[number]
            if len(set(entries.values())) > 1:
                pairs = tuple(sorted(entries.items()))
                collisions.append((number, pairs))
        return tuple(collisions)

    # ------------------------------------------------------------------
    # 单模式核对
    # ------------------------------------------------------------------
    def audit(self, architecture: Optional[str], mode: str) -> AuditReport:
        """核对某架构在某运行模式下的全部服务声明。"""
        pending: list[PendingItem] = []

        spec = self.package.architectures.get(architecture) if architecture else None
        if spec is None:
            pending.append(
                PendingItem(
                    kind=PendingKind.UNKNOWN_ARCH,
                    detail=f"发布包中未声明架构 {architecture!r}，全部条目待核",
                    architecture=architecture,
                )
            )
            empty = AuditReport(
                architecture=None,
                mode=mode,
                services={},
                pending=tuple(pending),
                number_collisions=self.number_collisions(),
            )
            return empty

        pending.extend(self._number_pending(spec))
        cycle_nodes, parent_pending = self._parent_structure(spec)
        pending.extend(parent_pending)
        order = self._topo_order(spec, cycle_nodes)

        all_states, removals_by_service, eval_pending = self._evaluate(spec, mode, order)
        pending.extend(eval_pending)

        reverse_map = self._reverse_map(spec)
        services_audit: dict[str, ServiceAudit] = {}
        for name in order:
            svc = spec.services[name]
            states = all_states[name]
            min_semantics = frozenset(
                spec.capability_map[n]
                for n in svc.minimum
                if n in spec.capability_map
            )
            excess: list[ExcessFinding] = []
            for semantic in sorted(states):
                if semantic in min_semantics:
                    continue
                state = states[semantic]
                excess.append(
                    ExcessFinding(
                        service=name,
                        semantic=semantic,
                        number=reverse_map.get(semantic),
                        inheritance_chain=state.origins,
                        explanation=self._explain_chain(name, semantic, state.origins),
                    )
                )
            services_audit[name] = ServiceAudit(
                service=name,
                effective=states,
                minimum_semantics=min_semantics,
                excess=tuple(excess),
                removals=tuple(removals_by_service.get(name, ())),
                pending=tuple(p for p in eval_pending if p.service == name),
            )

        return AuditReport(
            architecture=spec.name,
            mode=mode,
            services=services_audit,
            pending=self._dedupe_pending(pending),
            number_collisions=self.number_collisions(),
        )

    # ------------------------------------------------------------------
    # 模式切换核对
    # ------------------------------------------------------------------
    def switch_mode(
        self, architecture: Optional[str], old_mode: str, new_mode: str
    ) -> SwitchReport:
        """分析从 ``old_mode`` 切换到 ``new_mode`` 后的遗留授权。"""
        old_audit = self.audit(architecture, old_mode)
        new_audit = self.audit(architecture, new_mode)

        stale: list[StaleAncestorFinding] = []
        reconfirm: list[ReconfirmFinding] = []

        spec = self.package.architectures.get(architecture) if architecture else None
        if spec is not None:
            def active(mode: str, service: str) -> bool:
                modes = spec.services[service].modes
                return modes is None or mode in modes

            for name, old_svc_audit in old_audit.services.items():
                if not active(new_mode, name):
                    continue  # 新模式下不运行的进程不产生运行期依赖
                for semantic in sorted(old_svc_audit.effective):
                    state = old_svc_audit.effective[semantic]
                    chain_services = [o.service for o in state.origins]

                    # 1) 仍依赖旧祖先进程：溯源链上有新模式下停用的服务
                    stale_ancestors = [
                        svc_name
                        for svc_name in chain_services[:-1]
                        if not active(new_mode, svc_name)
                    ]
                    if stale_ancestors:
                        nearest = stale_ancestors[-1]  # 距当前服务最近的停用祖先
                        idx = chain_services.index(nearest)
                        inactive_chain = tuple(chain_services[idx:])
                        stale.append(
                            StaleAncestorFinding(
                                service=name,
                                semantic=semantic,
                                nearest_stale_ancestor=nearest,
                                inactive_chain=inactive_chain,
                                origins=state.origins,
                                explanation=(
                                    f"服务 {name} 的能力 {semantic} 仍经旧祖先进程 "
                                    f"{' -> '.join(inactive_chain)} 继承，"
                                    f"其中 {nearest} 在新模式 {new_mode!r} 下已停用"
                                ),
                            )
                        )

                    # 2) 需要重新确认：授权带旧模式条件
                    mode_origins = [
                        o
                        for o in state.origins
                        if o.kind is GrantKind.MODE_CONDITIONAL and o.mode == old_mode
                    ]
                    if mode_origins:
                        origin = mode_origins[0]
                        reconfirm.append(
                            ReconfirmFinding(
                                service=name,
                                semantic=semantic,
                                grant_service=origin.service,
                                granted_mode=old_mode,
                                number=origin.number,
                                explanation=(
                                    f"服务 {name} 的能力 {semantic} 源自 "
                                    f"{origin.service} 在旧模式 {old_mode!r} 下的条件授权"
                                    f"（编号 {origin.number}），切换到 {new_mode!r} 后"
                                    f"须重新确认"
                                ),
                            )
                        )

        merged_pending = self._dedupe_pending(
            [*old_audit.pending, *new_audit.pending]
        )
        return SwitchReport(
            architecture=spec.name if spec is not None else None,
            old_mode=old_mode,
            new_mode=new_mode,
            stale_ancestor=tuple(stale),
            reconfirm=tuple(reconfirm),
            pending=merged_pending,
            old_audit=old_audit,
            new_audit=new_audit,
        )

    # ------------------------------------------------------------------
    # 内部：校验
    # ------------------------------------------------------------------
    @staticmethod
    def _number_pending(spec: ArchitectureSpec) -> list[PendingItem]:
        pending: list[PendingItem] = []
        cmap = spec.capability_map
        for name, svc in spec.services.items():
            def check(number: int, where: str) -> None:
                if number not in cmap:
                    pending.append(
                        PendingItem(
                            kind=PendingKind.UNDECLARED_NUMBER,
                            detail=(
                                f"服务 {name} 的 {where} 引用了架构 {spec.name!r} "
                                f"未声明的编号 {number}"
                            ),
                            architecture=spec.name,
                            service=name,
                            number=number,
                            where=where,
                        )
                    )

            for number in svc.grants:
                check(number, "grants")
            for mode, numbers in svc.mode_grants:
                for number in numbers:
                    check(number, f"mode_grants[{mode}]")
            for number in svc.clears:
                check(number, "clears")
            for number in svc.minimum:
                check(number, "minimum")
        return pending

    @staticmethod
    def _parent_structure(
        spec: ArchitectureSpec,
    ) -> tuple[set[str], list[PendingItem]]:
        """返回 (处于父链环中的服务集合, 待核记录)。"""
        pending: list[PendingItem] = []
        for name, svc in spec.services.items():
            parent = svc.parent
            if parent is not None and parent not in spec.services:
                pending.append(
                    PendingItem(
                        kind=PendingKind.UNKNOWN_PARENT,
                        detail=(
                            f"服务 {name} 声明的父服务进程 {parent!r} "
                            f"在架构 {spec.name!r} 的清单中不存在"
                        ),
                        architecture=spec.name,
                        service=name,
                        where="parent",
                    )
                )

        cycle_nodes: set[str] = set()
        emitted_cycles: set[frozenset[str]] = set()
        for start in spec.services:
            seen: dict[str, int] = {}
            cur: Optional[str] = start
            while cur is not None and cur in spec.services:
                if cur in seen:
                    # 回走收集环成员
                    members: list[str] = []
                    node = cur
                    while True:
                        members.append(node)
                        node = spec.services[node].parent
                        if node == cur:
                            break
                    member_set = frozenset(members)
                    cycle_nodes.update(member_set)
                    if member_set not in emitted_cycles:
                        emitted_cycles.add(member_set)
                        pending.append(
                            PendingItem(
                                kind=PendingKind.PARENT_CYCLE,
                                detail=(
                                    f"父服务链存在环：{' -> '.join(members + [cur])}，"
                                    f"环上服务的继承关系待核"
                                ),
                                architecture=spec.name,
                                where="parent",
                            )
                        )
                    break
                seen[cur] = len(seen)
                cur = spec.services[cur].parent
        return cycle_nodes, pending

    @staticmethod
    def _topo_order(spec: ArchitectureSpec, cycle_nodes: set[str]) -> list[str]:
        """父在前、子在后的处理顺序；环上服务与不可达节点被排除。"""
        visited: set[str] = set()
        order: list[str] = []

        def visit(name: str) -> None:
            if name in visited or name in cycle_nodes:
                return
            parent = spec.services[name].parent
            if (
                parent is not None
            and parent in spec.services
            and parent not in cycle_nodes
            ):
                visit(parent)
            visited.add(name)
            order.append(name)

        for name in spec.services:
            visit(name)
        return order

    # ------------------------------------------------------------------
    # 内部：有效能力计算
    # ------------------------------------------------------------------
    def _evaluate(
        self, spec: ArchitectureSpec, mode: str, order: list[str]
    ) -> tuple[
        dict[str, dict[str, CapabilityState]],
        dict[str, list[RemovalFinding]],
        list[PendingItem],
    ]:
        all_states: dict[str, dict[str, CapabilityState]] = {}
        removals: dict[str, list[RemovalFinding]] = {}
        pending: list[PendingItem] = []
        cmap = spec.capability_map

        for name in order:
            svc = spec.services[name]
            states: dict[str, CapabilityState] = {}

            # 1) 继承父服务的有效能力，溯源链追加本服务的继承跳
            parent = svc.parent
            if parent and parent in all_states:
                for semantic, parent_state in all_states[parent].items():
                    states[semantic] = CapabilityState(
                        semantic=semantic,
                        origins=parent_state.origins
                        + (GrantOrigin(kind=GrantKind.INHERITED, service=name),),
                    )

            # 2) 清除继承链上的能力（仅当该能力当前确实有效才算实际撤去）
            for number in svc.clears:
                if number not in cmap:
                    continue  # 未声明编号已在校验阶段记为待核
                semantic = cmap[number]
                if semantic not in states:
                    continue
                grantor = states[semantic].origins[0].service
                removals.setdefault(name, []).append(
                    RemovalFinding(
                        service=name,
                        semantic=semantic,
                        number=number,
                        cleared_from=grantor,
                        explanation=(
                            f"服务 {name} 通过 clears（编号 {number}）实际撤去了"
                            f"继承自 {grantor} 的能力 {semantic}"
                        ),
                    )
                )
                del states[semantic]

            # 3) 直接授权：在本服务处重置溯源链
            for number in svc.grants:
                if number not in cmap:
                    continue
                semantic = cmap[number]
                states[semantic] = CapabilityState(
                    semantic=semantic,
                    origins=(
                        GrantOrigin(
                            kind=GrantKind.DIRECT, service=name, number=number
                        ),
                    ),
                )

            # 4) 模式条件授权：仅当前模式生效，同样在本服务重置溯源链
            for grant_mode, numbers in svc.mode_grants:
                if grant_mode != mode:
                    continue
                for number in numbers:
                    if number not in cmap:
                        continue
                    semantic = cmap[number]
                    states[semantic] = CapabilityState(
                        semantic=semantic,
                        origins=(
                            GrantOrigin(
                                kind=GrantKind.MODE_CONDITIONAL,
                                service=name,
                                mode=grant_mode,
                                number=number,
                            ),
                        ),
                    )

            all_states[name] = states

        return all_states, removals, pending

    # ------------------------------------------------------------------
    # 内部：工具
    # ------------------------------------------------------------------
    @staticmethod
    def _reverse_map(spec: ArchitectureSpec) -> dict[str, int]:
        reverse: dict[str, int] = {}
        for number, semantic in spec.capability_map.items():
            reverse.setdefault(semantic, number)
        return reverse

    @staticmethod
    def _dedupe_pending(items: list[PendingItem]) -> tuple[PendingItem, ...]:
        unique = {
            (
                item.kind,
                item.detail,
                item.architecture,
                item.service,
                item.number,
                item.where,
            ): item
            for item in items
        }
        return tuple(
            sorted(
                unique.values(),
                key=lambda i: (
                    str(i.architecture),
                    str(i.service),
                    i.kind.value,
                    str(i.where),
                    -1 if i.number is None else i.number,
                    i.detail,
                ),
            )
        )

    @staticmethod
    def _explain_chain(
        service: str, semantic: str, origins: tuple[GrantOrigin, ...]
    ) -> str:
        first = origins[0]
        if first.kind is GrantKind.DIRECT:
            head = (
                f"服务 {first.service} 直接声明授权 {semantic}"
                f"（本地编号 {first.number}）"
            )
        else:
            head = (
                f"服务 {first.service} 在模式 {first.mode!r} 下条件授权 {semantic}"
                f"（本地编号 {first.number}）"
            )
        hops = [o.service for o in origins[1:] if o.kind is GrantKind.INHERITED]
        if hops:
            tail = "；继承路径：" + " -> ".join([first.service, *hops])
        else:
            tail = ""
        if service != first.service and (not hops or hops[-1] != service):
            tail += f"；当前持有服务：{service}"
        return head + tail
