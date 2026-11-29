"""按时间生效的关系历史图。

录入四类事实，全部带半开生效区间：

1. ``add_person_device``：人员 -> 设备绑定；
2. ``add_device_admin``：设备 -> 恢复管理员（恢复控制域入口）绑定；
3. ``add_control_edge``：恢复管理员之间的分层控制关系
   （``child`` 归属于 ``parent`` 的控制之下，向上归并）；
4. ``add_takeover``：临时接管，``takeover_admin`` 在生效区间内
   临时接管 ``target_admin``——实现为该区间内一条
   ``target_admin -> takeover_admin`` 的附加控制边。

任意时刻的控制域 = 从票据对应恢复管理员出发，沿"当时生效的分层边 +
当时生效的接管边"向上做可达闭包（含起点自身）。因此接管期间签发的票
会把接管方并入控制域，接管结束后签发的票则不会，旧票保留签发时的结论。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from .errors import ControlCycleError, OverlappingBindingError, UnresolvedTicketError
from .intervals import Interval
from .models import WitnessTicket


class RelationshipHistory:
    def __init__(self) -> None:
        # 单目标绑定：源 -> [(目标, 区间)]
        self._person_device: Dict[Any, List[Tuple[Any, Interval]]] = defaultdict(list)
        self._device_admin: Dict[Any, List[Tuple[Any, Interval]]] = defaultdict(list)
        # 控制边（含分层边与接管边）：child -> [(parent, 区间, 是否接管)]
        self._control_edges: Dict[Any, List[Tuple[Any, Interval, bool]]] = defaultdict(
            list
        )

    # ------------------------------------------------------------------ 录入
    def add_person_device(
        self, person: Any, device: Any, start: Any = None, end: Any = None
    ) -> None:
        """录入人员-设备绑定，生效区间为 ``[start, end)``。"""
        self._add_binding(self._person_device, person, device, start, end, "人员-设备")

    def add_device_admin(
        self, device: Any, admin: Any, start: Any = None, end: Any = None
    ) -> None:
        """录入设备-恢复管理员绑定，生效区间为 ``[start, end)``。"""
        self._add_binding(self._device_admin, device, admin, start, end, "设备-管理员")

    def add_control_edge(
        self, child: Any, parent: Any, start: Any = None, end: Any = None
    ) -> None:
        """录入分层控制边：``child`` 向上归并到 ``parent``。"""
        interval = Interval(start, end)
        self._control_edges[child].append((parent, interval, False))

    def add_takeover(
        self,
        takeover_admin: Any,
        target_admin: Any,
        start: Any,
        end: Any,
    ) -> None:
        """录入临时接管。

        接管方 ``takeover_admin`` 在 ``[start, end)`` 内接管
        ``target_admin``：区间内新增一条
        ``target_admin -> takeover_admin`` 的控制边。
        接管必须是有明确边界的时间区间。
        """
        if start is None or end is None:
            raise ValueError("临时接管必须给出明确的 start 与 end 边界")
        interval = Interval(start, end)
        self._control_edges[target_admin].append(
            (takeover_admin, interval, True)
        )

    def _add_binding(
        self,
        table: Dict[Any, List[Tuple[Any, Interval]]],
        source: Any,
        target: Any,
        start: Any,
        end: Any,
        label: str,
    ) -> None:
        interval = Interval(start, end)
        for existing_target, existing_interval in table[source]:
            if existing_target != target and Interval.overlaps(
                interval, existing_interval
            ):
                raise OverlappingBindingError(
                    f"{label}绑定 {source!r} 在重叠时间段内同时指向 "
                    f"{existing_target!r} 与 {target!r}"
                )
        table[source].append((target, interval))

    # ------------------------------------------------------------------ 时点查询
    def device_of(self, person: Any, at: Any) -> Any:
        """返回 ``at`` 时刻该人员绑定的设备；无生效绑定则抛错。"""
        target = self._active_target(self._person_device.get(person, ()), at)
        if target is None:
            raise UnresolvedTicketError(
                f"人员 {person!r} 在时刻 {at!r} 没有生效的设备绑定"
            )
        return target

    def admin_of(self, device: Any, at: Any) -> Any:
        """返回 ``at`` 时刻该设备绑定的恢复管理员；无生效绑定则抛错。"""
        target = self._active_target(self._device_admin.get(device, ()), at)
        if target is None:
            raise UnresolvedTicketError(
                f"设备 {device!r} 在时刻 {at!r} 没有生效的恢复管理员绑定"
            )
        return target

    @staticmethod
    def _active_target(
        entries: Tuple[Tuple[Any, Interval], ...], at: Any
    ) -> Optional[Any]:
        for target, interval in entries:
            if interval.contains(at):
                return target
        return None

    def active_parents(self, admin: Any, at: Any) -> Tuple[Any, ...]:
        """``at`` 时刻从该管理员出发的全部生效控制边目标。"""
        return tuple(
            parent
            for parent, interval, _is_takeover in self._control_edges.get(admin, ())
            if interval.contains(at)
        )

    def control_domain(self, admin: Any, at: Any) -> FrozenSet[Any]:
        """计算 ``at`` 时刻管理员的控制域：分层边与接管边的向上可达闭包。"""
        seen: set = set()
        stack = [admin]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            for parent, interval, _is_takeover in self._control_edges.get(
                current, ()
            ):
                if interval.contains(at) and parent not in seen:
                    stack.append(parent)
        # 环检测：若沿生效边回到已访问节点，DFS 的 seen 机制不会无限循环，
        # 但控制域语义要求关系无环；这里对当前时点的活动子图显式检查。
        self._assert_acyclic(admin, at)
        return frozenset(seen)

    def _assert_acyclic(self, root: Any, at: Any) -> None:
        """对 ``root`` 在 ``at`` 时点的活动控制子图做 DFS 环检测。"""
        visiting: set = set()
        visited: set = set()

        def visit(node: Any) -> None:
            if node in visiting:
                raise ControlCycleError(
                    f"时刻 {at!r} 的控制关系（含接管边）在 {node!r} 处存在环"
                )
            if node in visited:
                return
            visiting.add(node)
            for parent in self.active_parents(node, at):
                visit(parent)
            visiting.discard(node)
            visited.add(node)

        visit(root)

    # ------------------------------------------------------------------ 票据解析
    def resolve_ticket(
        self, ticket: WitnessTicket, at: Optional[Any] = None
    ) -> Tuple[Any, Any, FrozenSet[Any]]:
        """把一张票解析为 ``(设备, 入口管理员, 控制域闭包)``。

        默认在票据的签发时刻解析；传入 ``at`` 可在其他时点（如当前时刻）
        解析，用于接管边界核验。
        """
        point = ticket.issued_at if at is None else at
        device = self.device_of(ticket.person, point)
        admin = self.admin_of(device, point)
        domain = self.control_domain(admin, point)
        return device, admin, domain

    def domain_of_ticket(
        self, ticket: WitnessTicket, at: Optional[Any] = None
    ) -> FrozenSet[Any]:
        """票据在指定时点的控制域（便捷封装）。"""
        return self.resolve_ticket(ticket, at)[2]
