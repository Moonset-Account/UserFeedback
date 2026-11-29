"""见证集合求解器。

约束（对最终选中的整个见证集合生效，而非仅限同一岗位内）：

1. 每个人员至多贡献一张票；
2. 任意两张票不能共用同一设备；
3. 任意两张票在各自签发时点解析出的控制域闭包不能相交；
4. 每个岗位（角色）满足其门槛席位数。

优化目标：先最大化可满足的岗位数；全部可满足时最小化总代价；
总代价相同则按选中票号排序元组的字典序决胜（票号小的方案优先）。

求解策略：先尝试完整岗位集合的分支限界 DFS；失败则按岗位组合大小
递减枚举，找到第一个可行的最大组合后，在同等大小的所有组合中选出
代价最小、票号字典序最小的方案。
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .errors import (
    DuplicateTicketError,
    InvalidRequirementError,
    UnresolvedTicketError,
)
from .history import RelationshipHistory
from .models import (
    Blocker,
    PlannedTicket,
    RoleBlockage,
    WitnessPlan,
    WitnessTicket,
)


class _Resolved:
    """一张票在签发时点解析后的可缓存视图。"""

    __slots__ = ("ticket", "device", "admin", "domain")

    def __init__(
        self,
        ticket: WitnessTicket,
        device: Any,
        admin: Any,
        domain: FrozenSet[Any],
    ) -> None:
        self.ticket = ticket
        self.device = device
        self.admin = admin
        self.domain = domain


class WitnessSolver:
    def __init__(self, history: RelationshipHistory) -> None:
        self.history = history

    # ------------------------------------------------------------------ 主入口
    def solve(
        self,
        tickets: Sequence[WitnessTicket],
        requirements: Dict[Any, int],
    ) -> WitnessPlan:
        """查找代价最低且满足全部岗位的见证集合。

        :param tickets: 已验签见证票，票号必须唯一。
        :param requirements: 岗位 -> 所需见证席位数。
        :returns: :class:`WitnessPlan`；不可行时 ``feasible=False``，
            其中给出最大可满足岗位组合与阻断控制域。
        """
        self._validate_inputs(tickets, requirements)

        role_counts = {
            role: count for role, count in requirements.items() if count > 0
        }
        resolved = self._resolve_all(tickets)

        by_role: Dict[Any, List[_Resolved]] = {}
        for item in resolved:
            by_role.setdefault(item.ticket.role, []).append(item)
        # 同岗位内：代价升序、票号升序，便于下界计算与稳定遍历。
        for items in by_role.values():
            items.sort(key=lambda r: (r.ticket.cost, r.ticket.ticket_id))

        all_roles = tuple(sorted(role_counts))

        # 第一轮：尝试完整岗位集合。
        found = self._search(all_roles, role_counts, by_role)
        if found is not None:
            return self._build_plan(
                found, role_counts, all_roles, feasible=True,
                by_role=by_role,
            )

        # 第二轮：按组合大小递减枚举最大可满足岗位组合。
        best: Optional[Tuple[float, Tuple[Any, ...], Tuple[_Resolved, ...]]] = None
        best_roles: Tuple[Any, ...] = ()
        for size in range(len(all_roles) - 1, -1, -1):
            for combo in combinations(all_roles, size):
                result = self._search(combo, role_counts, by_role)
                if result is None:
                    continue
                cost, ticket_key, chosen = result
                if (
                    best is None
                    or cost < best[0]
                    or (cost == best[0] and ticket_key < best[1])
                ):
                    best = result
                    best_roles = combo
            if best is not None:
                # 当前 size 已找到可行组合，更小的组合不再考虑。
                break

        assert best is not None  # 空组合恒可行
        return self._build_plan(
            best, role_counts, best_roles, feasible=False, by_role=by_role,
        )

    # ------------------------------------------------------------------ 输入校验与解析
    @staticmethod
    def _validate_inputs(
        tickets: Sequence[WitnessTicket], requirements: Dict[Any, int]
    ) -> None:
        seen_ids: set = set()
        for ticket in tickets:
            if ticket.ticket_id in seen_ids:
                raise DuplicateTicketError(
                    f"票号重复：{ticket.ticket_id!r}"
                )
            seen_ids.add(ticket.ticket_id)
        for role, count in requirements.items():
            if not isinstance(count, int) or count < 0:
                raise InvalidRequirementError(
                    f"岗位 {role!r} 的门槛必须是非负整数，实际为 {count!r}"
                )

    def _resolve_all(
        self, tickets: Sequence[WitnessTicket]
    ) -> List[_Resolved]:
        resolved: List[_Resolved] = []
        for ticket in tickets:
            device, admin, domain = self.history.resolve_ticket(ticket)
            resolved.append(_Resolved(ticket, device, admin, domain))
        return resolved

    # ------------------------------------------------------------------ 分支限界 DFS
    def _search(
        self,
        role_order: Tuple[Any, ...],
        role_counts: Dict[Any, int],
        by_role: Dict[Any, List[_Resolved]],
    ) -> Optional[Tuple[float, Tuple[Any, ...], Tuple[_Resolved, ...]]]:
        """对给定岗位组合求最优方案；不可行返回 ``None``。

        返回 ``(总代价, 票号排序元组, 选中项)``。
        """
        # 任一岗位候选不足，直接不可行。
        for role in role_order:
            if len(by_role.get(role, ())) < role_counts[role]:
                return None

        best_cost: Optional[float] = None
        best_key: Optional[Tuple[Any, ...]] = None
        best_chosen: Optional[Tuple[_Resolved, ...]] = None
        current_cost = 0.0
        used_people: set = set()
        used_devices: set = set()
        used_domains: FrozenSet[Any] = frozenset()
        chosen: List[_Resolved] = []

        def dfs(role_index: int, slot_index: int) -> bool:
            nonlocal best_cost, best_key, best_chosen, current_cost, used_domains

            if role_index >= len(role_order):
                key = tuple(sorted(r.ticket.ticket_id for r in chosen))
                if (
                    best_cost is None
                    or current_cost < best_cost
                    or (current_cost == best_cost and key < best_key)
                ):
                    best_cost = current_cost
                    best_key = key
                    best_chosen = tuple(chosen)
                return False  # 继续寻找可能更优的方案

            role = role_order[role_index]
            need = role_counts[role]
            next_role_index = role_index + 1
            next_slot = 0

            if slot_index + 1 >= need:
                next_state = (next_role_index, next_slot)
            else:
                next_state = (role_index, slot_index + 1)

            # 可采纳下界：当前代价 + 剩余每个席位的最小候选代价。
            lower_bound = current_cost + self._remaining_lower_bound(
                role_order, role_counts, role_index, slot_index, by_role
            )
            if best_cost is not None and lower_bound > best_cost:
                return False

            found_any = False
            for candidate in by_role.get(role, ()):
                t = candidate.ticket
                if t.person in used_people:
                    continue
                if candidate.device in used_devices:
                    continue
                if candidate.domain & used_domains:
                    continue

                chosen.append(candidate)
                used_people.add(t.person)
                used_devices.add(candidate.device)
                used_domains = used_domains | candidate.domain
                current_cost += t.cost

                dfs(next_state[0], next_state[1])
                found_any = True

                current_cost -= t.cost
                used_domains = used_domains - candidate.domain
                used_devices.discard(candidate.device)
                used_people.discard(t.person)
                chosen.pop()

            return found_any

        dfs(0, 0)
        if best_chosen is None:
            return None
        assert best_cost is not None and best_key is not None
        return best_cost, best_key, best_chosen

    @staticmethod
    def _remaining_lower_bound(
        role_order: Tuple[Any, ...],
        role_counts: Dict[Any, int],
        role_index: int,
        slot_index: int,
        by_role: Dict[Any, List[_Resolved]],
    ) -> float:
        """剩余席位的最小代价之和（忽略冲突，故为可采纳下界）。"""
        bound = 0.0
        # 当前岗位还需的席位（候选已按代价升序排列）。
        remaining_here = role_counts[role_order[role_index]] - slot_index
        candidates = by_role.get(role_order[role_index], ())
        for item in candidates[:remaining_here]:
            bound += item.ticket.cost
        # 后续岗位的全部席位。
        for role in role_order[role_index + 1 :]:
            need = role_counts[role]
            for item in by_role.get(role, ())[:need]:
                bound += item.ticket.cost
        return bound

    # ------------------------------------------------------------------ 结果组装与阻断分析
    def _build_plan(
        self,
        result: Tuple[float, Tuple[Any, ...], Tuple[_Resolved, ...]],
        requirements: Dict[Any, int],
        satisfied_roles: Tuple[Any, ...],
        feasible: bool,
        by_role: Dict[Any, List[_Resolved]],
    ) -> WitnessPlan:
        cost, _key, chosen = result
        planned = tuple(
            sorted(
                (
                    PlannedTicket(
                        ticket=item.ticket,
                        device=item.device,
                        control_domain=item.domain,
                    )
                    for item in chosen
                ),
                key=lambda p: p.ticket.ticket_id,
            )
        )
        blockages: Tuple[RoleBlockage, ...] = ()
        if not feasible:
            blockages = self._analyze_blockages(
                requirements, satisfied_roles, by_role, chosen
            )
        return WitnessPlan(
            feasible=feasible,
            selected=planned,
            total_cost=cost,
            satisfied_roles=satisfied_roles,
            requirement_counts=dict(requirements),
            role_blockages=blockages,
        )

    def _analyze_blockages(
        self,
        requirements: Dict[Any, int],
        satisfied_roles: Tuple[Any, ...],
        by_role: Dict[Any, List[_Resolved]],
        chosen: Tuple[_Resolved, ...],
    ) -> Tuple[RoleBlockage, ...]:
        """对每个未满足岗位的每个缺额席位给出阻断原因。"""
        used_people = {item.ticket.person for item in chosen}
        used_devices = {item.device for item in chosen}
        used_domains: FrozenSet[Any] = frozenset().union(
            *(item.domain for item in chosen)
        ) if chosen else frozenset()

        blockages: List[RoleBlockage] = []
        for role in sorted(requirements):
            if role in satisfied_roles:
                continue
            candidates = by_role.get(role, ())
            slot_blockers: List[Blocker] = []
            for item in candidates:
                reasons: List[str] = []
                blocking_nodes = item.domain & used_domains
                if blocking_nodes:
                    reasons.append(
                        f"控制域相交于 {sorted(blocking_nodes)!r}"
                    )
                if item.device in used_devices:
                    reasons.append(f"共用设备 {item.device!r}")
                if item.ticket.person in used_people:
                    # 人员限额同样记录，但不属于"控制域"阻断。
                    reasons.append(
                        f"人员 {item.ticket.person!r} 已贡献一张票"
                    )
                if reasons:
                    slot_blockers.append(
                        Blocker(
                            blocking_domains=tuple(sorted(blocking_nodes)),
                            shared_device=(
                                item.device
                                if item.device in used_devices
                                else None
                            ),
                            reason=(
                                f"票 {item.ticket.ticket_id!r}："
                                + "；".join(reasons)
                            ),
                        )
                    )
            if not candidates:
                slot_blockers.append(
                    Blocker(
                        blocking_domains=(),
                        shared_device=None,
                        reason="该岗位没有任何可用票据",
                    )
                )
            # 每个缺额席位复制一份同构阻断描述（门槛可能 >1）。
            for _ in range(requirements[role]):
                blockages.append(
                    RoleBlockage(
                        role=role,
                        candidate_ticket_ids=tuple(
                            sorted(item.ticket.ticket_id for item in candidates)
                        ),
                        blockers=tuple(slot_blockers),
                    )
                )
        return tuple(blockages)
