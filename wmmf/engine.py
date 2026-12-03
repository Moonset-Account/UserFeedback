"""精确加权最大最小公平求解引擎。

算法（有理数事件水填充，全部使用 :class:`fractions.Fraction`）
--------------------------------------------------------------
设流 ``i`` 的最低保证为 ``m_i``、上限为 ``M_i``、权重为 ``w_i > 0``，
令超出保证的余量为 ``x_i = r_i - m_i``，公平水位为
``lambda_i = x_i / w_i``。链路 ``l`` 在满足最低保证后的剩余容量为
``B_l = C_l - sum_{i 经过 l} m_i``（可行性检查通过时 ``B_l >= 0``）。

每一轮对“尚未冻结”的活跃流保持同一水位 ``t``（即 ``x_i = w_i t``），
计算下一个约束事件水位：

* 流上限事件：``t_cap_i = (M_i - m_i) / w_i``；
* 链路饱和事件：``t_link_l = R_l / W_l``，其中
  ``R_l`` 是扣除已冻结流后链路 ``l`` 的剩余余量，
  ``W_l = sum_{活跃 i 经过 l} w_i``。

取所有候选的最小值 ``t`` 作为下一水位。所有在 ``t`` 处绑定的约束同时
生效（并列饱和的流停在**同一水位**）：

* 上限绑定的流冻结在 ``x_i = M_i - m_i``，记录 ``cap`` 约束；
* 水位等于链路事件的链路在 ``t`` 处恰好饱和，其上所有仍活跃的流都被
  强制冻结在 ``x_i = w_i t``，记录该链路为瓶颈链路。

被冻结的流移出活跃集合，剩余容量按冻结分配精确扣减，进入下一轮。
每轮至少冻结一条流，因此至多 ``n`` 轮结束；最终每条流都有唯一的
有理数速率与冻结约束。

容量更新采用**整体重算**（不做增量修补），因此更新一条链路后得到的
结果与用新容量从头求解完全一致，也不会残留旧的冻结状态。
"""

from __future__ import annotations

from fractions import Fraction
from types import MappingProxyType
from typing import Iterable, Mapping

from .model import (
    AllocationResult,
    FeasibilityReport,
    Flow,
    FlowAllocation,
    FreezeConstraint,
    Link,
    MinimumGuaranteeError,
    MinContribution,
    MinViolation,
    NumberLike,
)

__all__ = [
    "AllocationEngine",
    "check_minimum_guarantees",
    "compute_allocation",
    "allocate",
]


def _index_links(links: Iterable[Link]) -> dict[str, Link]:
    table: dict[str, Link] = {}
    for link in links:
        if not isinstance(link, Link):
            raise TypeError(
                f"链路列表中的元素必须是 wmmf.Link，得到 {type(link).__name__}"
            )
        if link.id in table:
            raise ValueError(f"存在重复的链路 id：{link.id!r}")
        table[link.id] = link
    return table


def _index_flows(flows: Iterable[Flow], link_ids: Iterable[str]) -> dict[str, Flow]:
    known = set(link_ids)
    table: dict[str, Flow] = {}
    for flow in flows:
        if not isinstance(flow, Flow):
            raise TypeError(
                f"流列表中的元素必须是 wmmf.Flow，得到 {type(flow).__name__}"
            )
        if flow.id in table:
            raise ValueError(f"存在重复的流 id：{flow.id!r}")
        for lid in flow.path:
            if lid not in known:
                raise ValueError(
                    f"流 {flow.id!r} 的路径引用了不存在的链路 {lid!r}"
                )
        table[flow.id] = flow
    return table


def _check_minimums(
    link_map: Mapping[str, Link], flow_map: Mapping[str, Flow]
) -> FeasibilityReport:
    """逐链路汇总最低保证负载并判定超额端口。"""
    required: dict[str, Fraction] = {lid: Fraction(0) for lid in link_map}
    contributors: dict[str, list[MinContribution]] = {
        lid: [] for lid in link_map
    }
    for flow in flow_map.values():
        for lid in flow.path:
            required[lid] += flow.min_rate
            contributors[lid].append(
                MinContribution(flow_id=flow.id, min_rate=flow.min_rate)
            )

    violations: list[MinViolation] = []
    for lid, link in link_map.items():
        need = required[lid]
        if need > link.capacity:  # Fraction 精确比较
            violations.append(
                MinViolation(
                    link_id=lid,
                    capacity=link.capacity,
                    required_minimum=need,
                    excess=need - link.capacity,
                    contributions=tuple(contributors[lid]),
                )
            )
    return FeasibilityReport(
        feasible=not violations,
        violations=tuple(violations),
        min_loads=required,
    )


def _waterfill(
    link_map: Mapping[str, Link],
    flow_map: Mapping[str, Flow],
    report: FeasibilityReport,
) -> AllocationResult:
    """执行精确事件水填充，返回可行的 :class:`AllocationResult`。"""
    zero = Fraction(0)
    # 扣除全部最低保证后，每条链路可供余量分配的基础剩余容量 B_l。
    base_residual: dict[str, Fraction] = {
        lid: link.capacity - report.min_loads[lid]
        for lid, link in link_map.items()
    }

    fixed_surplus: dict[str, Fraction] = {}
    constraints_by_flow: dict[str, tuple[FreezeConstraint, ...]] = {}
    active: set[str] = set(flow_map)

    while active:
        # 1) 已冻结流占用后，各链路对活跃流的剩余容量 R_l。
        residual = dict(base_residual)
        # 2) 各链路上活跃流的权重和 W_l（路径重复出现按次数累计）。
        active_weight: dict[str, Fraction] = {lid: zero for lid in link_map}
        for fid in active:
            flow = flow_map[fid]
            for lid in flow.path:
                active_weight[lid] += flow.weight
        for fid, surplus in fixed_surplus.items():
            for lid in flow_map[fid].path:
                residual[lid] -= surplus

        # 3) 求下一个事件水位 t = min(所有上限事件, 所有链路事件)。
        next_level: Fraction | None = None

        def consider(level: Fraction) -> None:
            nonlocal next_level
            if next_level is None or level < next_level:
                next_level = level

        for fid in active:
            flow = flow_map[fid]
            if flow.max_rate is not None:
                cap_surplus = flow.max_rate - flow.min_rate
                consider(cap_surplus / flow.weight)
        for lid in link_map:
            weight_sum = active_weight[lid]
            if weight_sum > 0:
                consider(residual[lid] / weight_sum)

        # 只要 active 非空：要么存在带上限的流，要么每条流至少在一条
        # 链路上（路径非空且该链路 W_l>0），因此 next_level 必非 None。
        assert next_level is not None, "水填充事件水位计算为空（内部错误）"
        level = next_level

        # 4) 收集在该水位并列绑定的全部约束。
        frozen_now: dict[str, list[FreezeConstraint]] = {}

        for fid in active:
            flow = flow_map[fid]
            if flow.max_rate is None:
                continue
            cap_level = (flow.max_rate - flow.min_rate) / flow.weight
            if cap_level == level:  # 精确有理相等
                frozen_now.setdefault(fid, []).append(
                    FreezeConstraint(kind="cap", level=level, target=flow.max_rate)
                )

        for lid in link_map:
            weight_sum = active_weight[lid]
            if weight_sum == 0:
                continue
            link_level = residual[lid] / weight_sum
            if link_level == level:
                # 该链路在 level 处饱和：其上所有活跃流都停在同一水位。
                for fid in active:
                    if lid in flow_map[fid].path:
                        frozen_now.setdefault(fid, []).append(
                            FreezeConstraint(kind="link", level=level, target=lid)
                        )

        # 5) 提交冻结：x_i = w_i * level（上限事件时恰为 M_i - m_i）。
        for fid, constraints in frozen_now.items():
            flow = flow_map[fid]
            surplus = flow.weight * level
            fixed_surplus[fid] = surplus
            constraints_by_flow[fid] = tuple(constraints)
            active.remove(fid)

    # 6) 汇总速率、链路负载与结果对象。
    allocations: dict[str, FlowAllocation] = {}
    link_loads: dict[str, Fraction] = {lid: zero for lid in link_map}
    for fid, flow in flow_map.items():
        surplus = fixed_surplus[fid]
        rate = flow.min_rate + surplus
        for lid in flow.path:
            link_loads[lid] += rate
        allocations[fid] = FlowAllocation(
            flow_id=fid,
            rate=rate,
            min_rate=flow.min_rate,
            surplus=surplus,
            weight=flow.weight,
            water_level=surplus / flow.weight,
            cap_rate=flow.max_rate,
            constraints=constraints_by_flow[fid],
        )

    residual_capacity = {
        lid: link_map[lid].capacity - link_loads[lid] for lid in link_map
    }
    return AllocationResult(
        feasible=True,
        allocations=allocations,
        link_loads=link_loads,
        residual_capacity=residual_capacity,
        report=report,
    )


class AllocationEngine:
    """有状态的分配引擎：持有链路/流定义，可更新单条链路容量后重算。

    典型用法::

        engine = AllocationEngine(links=[...], flows=[...])
        result = engine.solve()                 # 先校验最低保证再分配
        result = engine.update_link_capacity("L1", 20)  # 改容量并重算
        print(result.rate_of("f1"))
    """

    def __init__(self, links: Iterable[Link], flows: Iterable[Flow]):
        self._links = _index_links(links)
        self._flows = _index_flows(flows, self._links.keys())
        self._report: FeasibilityReport | None = None
        self._result: AllocationResult | None = None

    @property
    def links(self) -> Mapping[str, Link]:
        """当前链路表（只读视图）。"""
        return MappingProxyType(self._links)

    @property
    def flows(self) -> Mapping[str, Flow]:
        """当前流表（只读视图）。"""
        return MappingProxyType(self._flows)

    @property
    def last_result(self) -> AllocationResult | None:
        """最近一次 :meth:`solve` / :meth:`update_link_capacity` 的结果。"""
        return self._result

    def check_minimum_guarantees(self) -> FeasibilityReport:
        """只做第一步：验证全部最低保证并返回超额端口报告。"""
        self._report = _check_minimums(self._links, self._flows)
        return self._report

    def solve(self) -> AllocationResult:
        """校验最低保证并执行精确加权最大最小分配。

        最低保证不可行时返回 ``feasible=False`` 的结果（含全部超额端口
        明细），不抛出异常；需要严格模式请用 :meth:`allocate`。
        """
        report = self.check_minimum_guarantees()
        if not report.feasible:
            result = AllocationResult(
                feasible=False,
                allocations={},
                link_loads=dict(report.min_loads),
                residual_capacity={
                    lid: self._links[lid].capacity - report.min_loads[lid]
                    for lid in self._links
                },
                report=report,
            )
            self._result = result
            return result
        result = _waterfill(self._links, self._flows, report)
        self._result = result
        return result

    def allocate(self) -> AllocationResult:
        """与 :meth:`solve` 相同，但最低保证不可行时抛出
        :class:`MinimumGuaranteeError`。
        """
        result = self.solve()
        if not result.feasible:
            assert result.report is not None
            raise MinimumGuaranteeError(result.report)
        return result

    def update_link_capacity(
        self, link_id: str, capacity: NumberLike
    ) -> AllocationResult:
        """更新**单条**链路的容量并立即从头重新计算。

        :param link_id: 已存在的链路 id；不存在时抛出 :class:`KeyError`。
        :param capacity: 新容量（非负有理数，支持 int/str/Fraction）。
        :returns: 重算后的 :class:`AllocationResult`。

        重算始终基于当前完整拓扑，因此更新一条共享链路的容量后，
        只有受该链路瓶颈约束（或其最低保证负载发生变化）的流才会改变；
        被自身上限或其他瓶颈链路冻结的流速率保持不变。
        """
        if link_id not in self._links:
            raise KeyError(f"未知链路 id：{link_id!r}")
        self._links[link_id] = Link(link_id, capacity)
        return self.solve()

    #: 语义别名。
    set_link_capacity = update_link_capacity


def check_minimum_guarantees(
    links: Iterable[Link], flows: Iterable[Flow]
) -> FeasibilityReport:
    """函数式入口：验证全部最低保证，返回超额端口报告。"""
    link_map = _index_links(links)
    flow_map = _index_flows(flows, link_map.keys())
    return _check_minimums(link_map, flow_map)


def compute_allocation(
    links: Iterable[Link], flows: Iterable[Flow]
) -> AllocationResult:
    """函数式入口：构建一次性引擎并求解，永不因最低保证不可行而抛异常。

    不可行时返回 ``AllocationResult(feasible=False, ...)``。
    """
    return AllocationEngine(links, flows).solve()


def allocate(links: Iterable[Link], flows: Iterable[Flow]) -> AllocationResult:
    """函数式严格入口：最低保证不可行时抛出 :class:`MinimumGuaranteeError`。"""
    return AllocationEngine(links, flows).allocate()
