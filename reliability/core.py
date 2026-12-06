"""离散时刻服务可靠性计算的核心实现。

模型约定（与 README 保持一致）：

* 时间按离散拍推进，第 ``0`` 拍为演练初始拍：所有部件完好，服务必定可用。
* 每拍开始时的运行态决定该拍服务是否可用；拍内各老化部件按“当前年龄对应
  的下一拍失效概率”抽样一次，拍末统一结算年龄增长与失效。
* 冷备在启用前不老化（含切换拍），切换成功后的下一拍才以主用件身份老化；
  热备只要未失效，每拍都老化。
* 主用件失效后进入一拍 ``switching``：该拍服务不可用；拍末以有理概率 ``q``
  切换成功（``q = 1 - switch_failure_probability``）。切换失败视为目标备件
  启用失败并被标记失效，若仍有其它可用备件则下一拍继续切换，否则子服务进入
  永久 ``down``。演练期间不维修，失效态不可逆。
* 物理部件全局唯一：同一部件可被多个子服务引用，每拍只抽样一次失效状态。
* 总服务可用当且仅当全部子服务都处于 ``up``（串联语义）。

所有概率与聚合结果均为 :class:`fractions.Fraction`，适合小规模输入下逐项复算。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Mapping, Optional, Sequence

_UP = "up"
_SWITCHING = "switching"
_DOWN = "down"


# ---------------------------------------------------------------------------
# 对外规格定义
# ---------------------------------------------------------------------------


def _as_probability(value: object, name: str) -> Fraction:
    """把输入统一成 ``[0, 1]`` 内的精确有理数，拒绝 float。"""
    if isinstance(value, float):
        raise TypeError(
            f"{name} 不能使用 float；请用 int / str / Fraction 表达精确有理数"
        )
    try:
        result = Fraction(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{name} 无法转换为有理数: {value!r}") from exc
    if result < 0 or result > 1:
        raise ValueError(f"{name} 必须落在 [0, 1] 内，实际为 {result}")
    return result


@dataclass(frozen=True)
class ComponentSpec:
    """一个物理部件。

    :param component_id: 全局唯一 id；多个子服务可引用同一个 id。
    :param component_type: 部件类型，用于查失效概率表。
    :param initial_age: 演练开始时已服役的拍数（非负整数）。
    """

    component_id: str
    component_type: str
    initial_age: int = 0


@dataclass(frozen=True)
class StandbySpec:
    """一个备件。``cold=True`` 为冷备，否则为热备。"""

    component_id: str
    cold: bool


@dataclass(frozen=True)
class SubServiceSpec:
    """一个子服务的主备拓扑。

    :param name: 子服务名（唯一）。
    :param primary_component_id: 主用部件 id。
    :param standbys: 有序备件列表，按列表顺序尝试切换。
    :param switch_failure_probability: 单次切换失败的有理概率，每次切换独立抽样。
    """

    name: str
    primary_component_id: str
    standbys: Sequence[StandbySpec] = ()
    switch_failure_probability: Fraction = Fraction(0)


@dataclass(frozen=True)
class Topology:
    """一次容量演练的完整输入。"""

    components: Sequence[ComponentSpec]
    sub_services: Sequence[SubServiceSpec]
    # failure_tables[类型][年龄] = 该年龄下“下一拍失效”的有理概率
    failure_tables: Mapping[str, Mapping[int, Fraction]]


@dataclass(frozen=True)
class DrillResult:
    """演练结果，全部字段为精确有理数或由有理数构成的容器。"""

    horizon: int
    #: 总服务每拍可用率，``availability[t]`` 对应第 t 拍，长度 horizon + 1
    availability: list[Fraction]
    #: 各子服务每拍可用率
    sub_service_availability: dict[str, list[Fraction]]
    #: 首次不可用时刻分布：拍号 -> 概率质量
    first_unavailable_dist: dict[int, Fraction]
    #: 演练窗口内从未出现不可用拍的概率
    no_unavailable_probability: Fraction
    #: 首次不可用之后、窗口内又恢复过可用的轨迹分布（短暂停顿后恢复）
    first_outage_recovered_dist: dict[int, Fraction]
    #: 首次不可用之后、窗口内未再恢复的轨迹分布（与上者互斥）
    first_outage_unrecovered_dist: dict[int, Fraction]
    #: 每条轨迹经历的“down 一拍后下一拍立即 up”次数分布（含 0 次）
    brief_interruption_count_dist: dict[int, Fraction]
    #: 至少发生一次短暂停顿后恢复的概率
    brief_interruption_probability: Fraction
    #: 进入永久不可用（down）的首拍分布
    terminal_failure_time_dist: dict[int, Fraction]
    #: 窗口内未进入永久不可用的概率
    no_terminal_failure_probability: Fraction
    #: 末拍合并后的轨迹状态数（便于核对枚举规模）
    trajectory_count: int


# ---------------------------------------------------------------------------
# 编译与校验
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    components: list[ComponentSpec]
    tables: dict[str, dict[int, Fraction]]
    sub_services: list[SubServiceSpec]
    id_index: dict[str, int]
    standby_ids: list[list[str]]
    hot_ids: list[set[str]]
    switch_failure: list[Fraction]


def _compile(topology: Topology) -> _Plan:
    components = list(topology.components)
    if not components:
        raise ValueError("拓扑至少需要一个部件")

    component_ids = [c.component_id for c in components]
    if any(not isinstance(cid, str) or not cid for cid in component_ids):
        raise ValueError("部件 id 必须是非空字符串")
    if len(set(component_ids)) != len(component_ids):
        raise ValueError("部件 id 必须全局唯一，重复 id 不允许")

    for c in components:
        if not isinstance(c.initial_age, int) or isinstance(c.initial_age, bool):
            raise TypeError(f"部件 {c.component_id} 的 initial_age 必须是非负整数")
        if c.initial_age < 0:
            raise ValueError(f"部件 {c.component_id} 的 initial_age 不能为负")

    tables: dict[str, dict[int, Fraction]] = {}
    for ctype, table in topology.failure_tables.items():
        normalized: dict[int, Fraction] = {}
        for age, prob in table.items():
            if not isinstance(age, int) or isinstance(age, bool) or age < 0:
                raise ValueError(f"失效概率表 {ctype} 的年龄键必须是非负整数")
            normalized[age] = _as_probability(prob, f"失效概率 {ctype}[{age}]")
        tables[ctype] = normalized

    for c in components:
        if c.component_type not in tables:
            raise ValueError(f"部件类型 {c.component_type!r} 缺少失效概率表")

    sub_services = list(topology.sub_services)
    if not sub_services:
        raise ValueError("拓扑至少需要一个子服务")
    names = [s.name for s in sub_services]
    if len(set(names)) != len(names):
        raise ValueError("子服务名必须唯一")

    id_index = {cid: i for i, cid in enumerate(component_ids)}
    standby_ids: list[list[str]] = []
    hot_ids: list[set[str]] = []
    switch_failure: list[Fraction] = []

    for sub in sub_services:
        if sub.primary_component_id not in id_index:
            raise ValueError(f"子服务 {sub.name} 的主用部件 {sub.primary_component_id!r} 不存在")
        sids = [sb.component_id for sb in sub.standbys]
        if len(set(sids)) != len(sids):
            raise ValueError(f"子服务 {sub.name} 的备件 id 不能重复")
        if sub.primary_component_id in sids:
            raise ValueError(f"子服务 {sub.name} 的主用部件不能同时作为备件")
        for cid in sids:
            if cid not in id_index:
                raise ValueError(f"子服务 {sub.name} 引用了不存在的部件 {cid!r}")
        standby_ids.append(sids)
        hot_ids.append({sb.component_id for sb in sub.standbys if not sb.cold})
        switch_failure.append(
            _as_probability(
                sub.switch_failure_probability,
                f"子服务 {sub.name} 的切换失败概率",
            )
        )

    return _Plan(
        components=components,
        tables=tables,
        sub_services=sub_services,
        id_index=id_index,
        standby_ids=standby_ids,
        hot_ids=hot_ids,
        switch_failure=switch_failure,
    )


# ---------------------------------------------------------------------------
# 枚举运行态
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CompState:
    age: int
    failed: bool


@dataclass(frozen=True)
class _SubState:
    mode: str  # up / switching / down
    active: Optional[str]
    target: Optional[str]


@dataclass(frozen=True)
class _TrajState:
    comps: tuple[_CompState, ...]
    subs: tuple[_SubState, ...]
    first_down: Optional[int]
    brief_count: int
    recovered: bool
    terminal_time: Optional[int]


def _first_working(
    ordered_ids: Sequence[str],
    comps: Sequence[_CompState],
    id_index: Mapping[str, int],
) -> Optional[str]:
    for cid in ordered_ids:
        if not comps[id_index[cid]].failed:
            return cid
    return None


def _component_branches(
    traj: _TrajState,
    plan: _Plan,
    aging: list[bool],
) -> list[tuple[tuple[_CompState, ...], Fraction]]:
    """阶段 A：本拍各物理部件的失效抽样（共享部件只抽一次）。"""
    per_comp: list[list[tuple[_CompState, Fraction]]] = []
    for j, state in enumerate(traj.comps):
        if state.failed or not aging[j]:
            per_comp.append([(state, Fraction(1))])
            continue
        ctype = plan.components[j].component_type
        table = plan.tables[ctype]
        if state.age not in table:
            raise KeyError(
                f"部件类型 {ctype!r} 缺少年龄 {state.age} 的下一拍失效概率"
            )
        fail_prob = table[state.age]
        options: list[tuple[_CompState, Fraction]] = []
        survive_prob = 1 - fail_prob
        if survive_prob > 0:
            options.append((_CompState(state.age + 1, False), survive_prob))
        if fail_prob > 0:
            options.append((_CompState(state.age + 1, True), fail_prob))
        per_comp.append(options)

    outcomes: list[tuple[tuple[_CompState, ...], Fraction]] = [
        ((), Fraction(1))
    ]
    for options in per_comp:
        outcomes = [
            (prefix + (nxt,), mass * branch_mass)
            for prefix, mass in outcomes
            for nxt, branch_mass in options
        ]
    return outcomes


def _resolve_sub(
    sub_index: int,
    sub: _SubState,
    comps: tuple[_CompState, ...],
    mass: Fraction,
    plan: _Plan,
) -> list[tuple[tuple[_CompState, ...], _SubState, Fraction]]:
    """阶段 B：单个子服务在拍末的主备逻辑与切换抽样。"""
    idx = plan.id_index

    if sub.mode == _DOWN:
        return [(comps, sub, mass)]

    if sub.mode == _UP:
        active_state = comps[idx[sub.active]]
        if not active_state.failed:
            return [(comps, sub, mass)]
        candidate = _first_working(plan.standby_ids[sub_index], comps, idx)
        if candidate is None:
            return [(comps, _SubState(_DOWN, None, None), mass)]
        return [(comps, _SubState(_SWITCHING, None, candidate), mass)]

    # switching：本拍服务不可用，拍末结算切换结果
    target_pos = idx[sub.target]
    fail_prob = plan.switch_failure[sub_index]
    success_prob = 1 - fail_prob

    if comps[target_pos].failed:
        # 热备目标在切换拍内已失效，切换必然失败
        candidate = _first_working(plan.standby_ids[sub_index], comps, idx)
        nxt = (
            _SubState(_DOWN, None, None)
            if candidate is None
            else _SubState(_SWITCHING, None, candidate)
        )
        return [(comps, nxt, mass)]

    results: list[tuple[tuple[_CompState, ...], _SubState, Fraction]] = []
    if success_prob > 0:
        results.append(
            (comps, _SubState(_UP, sub.target, None), mass * success_prob)
        )
    if fail_prob > 0:
        # 切换失败：目标备件启用失败并标记失效，尝试下一个备件
        marked = (
            comps[:target_pos]
            + (_CompState(comps[target_pos].age, True),)
            + comps[target_pos + 1 :]
        )
        candidate = _first_working(plan.standby_ids[sub_index], marked, idx)
        nxt = (
            _SubState(_DOWN, None, None)
            if candidate is None
            else _SubState(_SWITCHING, None, candidate)
        )
        results.append((marked, nxt, mass * fail_prob))
    return results


def _advance(
    states: dict[_TrajState, Fraction],
    tick: int,
    plan: _Plan,
) -> dict[_TrajState, Fraction]:
    next_states: dict[_TrajState, Fraction] = {}
    n_comp = len(plan.components)

    for traj, mass in states.items():
        # 本拍老化资格：主用件老化；热备只要未失效就一直老化；冷备启用前冻结
        aging = [False] * n_comp
        for k, sub in enumerate(traj.subs):
            if sub.mode == _UP and sub.active is not None:
                aging[plan.id_index[sub.active]] = True
        for k in range(len(plan.sub_services)):
            for cid in plan.hot_ids[k]:
                pos = plan.id_index[cid]
                if not traj.comps[pos].failed:
                    aging[pos] = True

        current_up = all(s.mode == _UP for s in traj.subs)

        for comps_after_a, mass_a in _component_branches(traj, plan, aging):
            # 阶段 B：逐个子服务结算，切换抽样彼此独立
            phase_b: list[tuple[tuple[_CompState, ...], tuple[_SubState, ...], Fraction]] = [
                (comps_after_a, traj.subs, mass * mass_a)
            ]
            for k, sub0 in enumerate(traj.subs):
                expanded: list[
                    tuple[tuple[_CompState, ...], tuple[_SubState, ...], Fraction]
                ] = []
                for comps_b, subs_b, mass_b in phase_b:
                    for comps_c, new_sub, mass_c in _resolve_sub(
                        k, subs_b[k], comps_b, mass_b, plan
                    ):
                        new_subs = subs_b[:k] + (new_sub,) + subs_b[k + 1 :]
                        expanded.append((comps_c, new_subs, mass_c))
                phase_b = expanded

            for comps_c, subs_c, mass_c in phase_b:
                next_up = all(s.mode == _UP for s in subs_c)
                first_down = traj.first_down
                if first_down is None and not next_up:
                    first_down = tick + 1
                brief_count = traj.brief_count + (
                    1 if (not current_up) and next_up else 0
                )
                recovered = traj.recovered or (
                    traj.first_down is not None and next_up
                )
                terminal_time = traj.terminal_time
                if terminal_time is None and any(
                    s.mode == _DOWN for s in subs_c
                ):
                    terminal_time = tick + 1

                nxt = _TrajState(
                    comps=comps_c,
                    subs=subs_c,
                    first_down=first_down,
                    brief_count=brief_count,
                    recovered=recovered,
                    terminal_time=terminal_time,
                )
                next_states[nxt] = next_states.get(nxt, Fraction(0)) + mass_c

    return next_states


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def evaluate(topology: Topology, horizon: int) -> DrillResult:
    """对给定拓扑执行 ``horizon`` 拍的精确枚举演练。

    :param topology: 部件、主备拓扑与按年龄给出的失效概率表。
    :param horizon: 演练拍数（非负整数）；返回数组长度为 horizon + 1。
    """
    if not isinstance(horizon, int) or isinstance(horizon, bool) or horizon < 0:
        raise ValueError("horizon 必须是非负整数")

    plan = _compile(topology)

    initial_comps = tuple(
        _CompState(age=c.initial_age, failed=False) for c in plan.components
    )
    initial_subs = tuple(
        _SubState(_UP, sub.primary_component_id, None) for sub in plan.sub_services
    )
    states: dict[_TrajState, Fraction] = {
        _TrajState(
            comps=initial_comps,
            subs=initial_subs,
            first_down=None,
            brief_count=0,
            recovered=False,
            terminal_time=None,
        ): Fraction(1)
    }

    availability: list[Fraction] = []
    sub_availability: dict[str, list[Fraction]] = {
        sub.name: [] for sub in plan.sub_services
    }

    for tick in range(horizon + 1):
        up_mass = Fraction(0)
        per_sub_mass = {sub.name: Fraction(0) for sub in plan.sub_services}
        for traj, mass in states.items():
            flags = [s.mode == _UP for s in traj.subs]
            if all(flags):
                up_mass += mass
            for sub, flag in zip(plan.sub_services, flags):
                if flag:
                    per_sub_mass[sub.name] += mass
        availability.append(up_mass)
        for name in sub_availability:
            sub_availability[name].append(per_sub_mass[name])

        if tick == horizon:
            break
        states = _advance(states, tick, plan)

    first_dist: dict[int, Fraction] = {}
    recovered_dist: dict[int, Fraction] = {}
    unrecovered_dist: dict[int, Fraction] = {}
    brief_dist: dict[int, Fraction] = {}
    terminal_dist: dict[int, Fraction] = {}
    no_unavailable = Fraction(0)

    for traj, mass in states.items():
        if traj.first_down is None:
            no_unavailable += mass
        else:
            first_dist[traj.first_down] = (
                first_dist.get(traj.first_down, Fraction(0)) + mass
            )
            target = recovered_dist if traj.recovered else unrecovered_dist
            target[traj.first_down] = target.get(traj.first_down, Fraction(0)) + mass

        brief_dist[traj.brief_count] = (
            brief_dist.get(traj.brief_count, Fraction(0)) + mass
        )
        if traj.terminal_time is not None:
            terminal_dist[traj.terminal_time] = (
                terminal_dist.get(traj.terminal_time, Fraction(0)) + mass
            )

    brief_probability = sum(
        (mass for count, mass in brief_dist.items() if count >= 1),
        Fraction(0),
    )
    no_terminal = Fraction(1) - sum(terminal_dist.values(), Fraction(0))

    return DrillResult(
        horizon=horizon,
        availability=availability,
        sub_service_availability=sub_availability,
        first_unavailable_dist=dict(sorted(first_dist.items())),
        no_unavailable_probability=no_unavailable,
        first_outage_recovered_dist=dict(sorted(recovered_dist.items())),
        first_outage_unrecovered_dist=dict(sorted(unrecovered_dist.items())),
        brief_interruption_count_dist=dict(sorted(brief_dist.items())),
        brief_interruption_probability=brief_probability,
        terminal_failure_time_dist=dict(sorted(terminal_dist.items())),
        no_terminal_failure_probability=no_terminal,
        trajectory_count=len(states),
    )
