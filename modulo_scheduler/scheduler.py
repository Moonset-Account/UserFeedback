"""模数调度求解、下界计算与多迭代回放校验。

约束（II 为启动间隔，s_i 为操作 i 在发射窗口 [0, window) 内的起始拍）：

1. 依赖边 src->dst，距离 d，延迟 l：
       s_dst - s_src + d*II >= l
   d=0 是同迭代内依赖，d>=1 是循环携带依赖。
2. 资源占用（Reservation(unit, offset, capacity)）：
   操作 i 的第 k 次迭代在绝对拍 s_i + k*II + offset 占用 unit。
   任意绝对拍上同一 unit 的占用数不得超过其 capacity。
   等价的模数形式：(s_i + offset) mod II 在同一槽位上的占用数不超过 capacity。
   offset 允许 >= II，即占用段可以跨周期尾。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .model import Dependence, Operation, Problem


# ---------------------------------------------------------------------------
# 结果数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduleResult:
    """solve 的结果。

    feasible=True 时 ii 与 start_times 有效；feasible=False 时 reason 给出结论。
    """

    feasible: bool
    ii: int | None = None
    start_times: dict[str, int] | None = None
    lower_bound_ii: int | None = None
    recurrence_mii: int | None = None
    resource_mii: int | None = None
    reason: str = ""


@dataclass(frozen=True)
class PlaybackStep:
    """回放中的一次资源占用事件。"""

    iteration: int
    operation: str
    absolute_time: int
    unit: object
    offset: int


@dataclass(frozen=True)
class PlaybackReport:
    """多迭代展开回放报告。"""

    ii: int
    start_times: dict[str, int]
    iterations: tuple[int, ...]
    steps: tuple[PlaybackStep, ...]
    resource_timeline: dict[object, dict[int, tuple[str, ...]]]
    violations: tuple[str, ...]
    valid: bool


# ---------------------------------------------------------------------------
# 循环枚举与下界
# ---------------------------------------------------------------------------


def _enumerate_cycles(problem: Problem) -> list[list[Dependence]]:
    """枚举依赖图中的所有简单有向环（含自环）。

    经典做法：以每个节点 start 为根做 DFS，只允许经过下标 >= start 的节点，
    回到 start 即得到一个以 start 为最小下标的规范环，天然无重复。
    """
    idx = problem.op_index
    n = len(problem.operations)
    adj: list[list[Dependence]] = [[] for _ in range(n)]
    for edge in problem.dependences:
        adj[idx[edge.src]].append(edge)

    cycles: list[list[Dependence]] = []
    on_stack = [False] * n
    edge_stack: list[Dependence] = []

    def dfs(u: int, start: int) -> None:
        on_stack[u] = True
        for edge in adj[u]:
            v = idx[edge.dst]
            if v < start:
                continue
            if v == start:
                cycles.append(edge_stack + [edge])
            elif not on_stack[v]:
                edge_stack.append(edge)
                dfs(v, start)
                edge_stack.pop()
        on_stack[u] = False

    for start in range(n):
        dfs(start, start)
    return cycles


def recurrence_mii(problem: Problem) -> tuple[int, bool]:
    """递归下界 RecMII。

    返回 (下界, 硬不可行)。存在距离全为 0 的环时数据依赖永远无法满足，硬不可行。
    环 C 的约束：sum(distance)*II >= sum(latency)，因此
    RecMII = max_C ceil(sum(latency) / sum(distance))。
    """
    cycles = _enumerate_cycles(problem)
    if not cycles:
        return 1, False
    mii = 1
    for cycle in cycles:
        total_latency = sum(problem.edge_latency(e) for e in cycle)
        total_distance = sum(e.distance for e in cycle)
        if total_distance == 0:
            return 0, True
        mii = max(mii, math.ceil(total_latency / total_distance))
    return mii, False


def resource_mii(problem: Problem) -> int:
    """资源下界 ResMII = max_unit ceil(每迭代占用数 / 单元容量)。"""
    demand: dict[object, list[int]] = {}
    for op in problem.operations:
        for r in op.reservations:
            demand.setdefault(r.unit, []).append(r.capacity)
    mii = 1
    for unit, capacities in demand.items():
        capacity = capacities[0]
        mii = max(mii, math.ceil(len(capacities) / capacity))
    return mii


def lower_bounds(problem: Problem) -> dict[str, object]:
    """汇总下界信息，便于调用方观察搜索区间是如何确定的。"""
    rec_mii, hard_infeasible = recurrence_mii(problem)
    res_mii = resource_mii(problem)
    return {
        "recurrence_mii": rec_mii,
        "resource_mii": res_mii,
        "lower_bound_ii": max(rec_mii, res_mii, problem.min_ii),
        "hard_infeasible": hard_infeasible,
    }


# ---------------------------------------------------------------------------
# 固定 II 下的回溯求解
# ---------------------------------------------------------------------------


def _prune_edges(
    domains: list[set[int]],
    edges: list[tuple[int, int, int, int]],
) -> bool:
    """依赖差约束传播到不动点，失败返回 False。

    边编码 (src, dst, distance, delta)，约束为 s_dst - s_src >= delta，
    其中 delta = latency - distance*II 已在调用处并入。
    """
    changed = True
    while changed:
        changed = False
        for s, d, _distance, delta in edges:            # 对 src：必须存在 dst 满足 dst >= src + delta
            new_src = {
                x for x in domains[s] if any(y >= x + delta for y in domains[d])
            }
            if not new_src:
                return False
            if len(new_src) != len(domains[s]):
                domains[s] = new_src
                changed = True
            # 对 dst：必须存在 src 满足 src <= dst - delta
            new_dst = {
                y for y in domains[d] if any(x <= y - delta for x in domains[s])
            }
            if not new_dst:
                return False
            if len(new_dst) != len(domains[d]):
                domains[d] = new_dst
                changed = True
    return True


def _prune_resources(
    domains: list[set[int]],
    assigned: dict[int, int],
    ops: tuple[Operation, ...],
    ii: int,
) -> bool:
    """资源模数占用约束的前向检查。

    只做可靠的单值剔除：候选值会让该操作自身占用超容量、或与已分配操作
    碰撞时才删除。未分配操作之间的冲突交给回溯枚举处理（操作数 <= 8、
    窗口有限，规模可控），避免激进的全局弧一致性误删可行值。
    """
    n = len(ops)
    # 单元容量表（同单元的容量约定一致）与已分配操作的模数槽硬计数
    capacity: dict[object, int] = {}
    for op in ops:
        for r in op.reservations:
            capacity[r.unit] = r.capacity
    used: dict[tuple[object, int], int] = {}
    for i, base in assigned.items():
        for r in ops[i].reservations:
            key = (r.unit, (base + r.offset) % ii)
            used[key] = used.get(key, 0) + 1
            if used[key] > r.capacity:
                return False

    unassigned = [i for i in range(n) if i not in assigned]
    for i in unassigned:
        feasible_values: set[int] = set()
        for value in domains[i]:
            # 该候选值下本操作各占用段的槽位计数（多重集）
            self_load: dict[tuple[object, int], int] = {}
            ok = True
            for r in ops[i].reservations:
                key = (r.unit, (value + r.offset) % ii)
                self_load[key] = self_load.get(key, 0) + 1
                # 自身重复占用超容量，或叠加已分配占用后超容量
                if self_load[key] > capacity[r.unit]:
                    ok = False
                    break
                if used.get(key, 0) + self_load[key] > capacity[r.unit]:
                    ok = False
                    break
            if ok:
                feasible_values.add(value)
        if not feasible_values:
            return False
        domains[i] = feasible_values
    return True


def _backtrack(
    domains: list[set[int]],
    assigned: dict[int, int],
    edges: list[tuple[int, int, int, int]],
    ops: tuple[Operation, ...],
    ii: int,
) -> dict[int, int] | None:
    n = len(ops)
    if len(assigned) == n:
        return dict(assigned)

    # MRV：选候选值最少的未分配变量
    candidate = min(
        (i for i in range(n) if i not in assigned),
        key=lambda i: len(domains[i]),
    )
    for value in sorted(domains[candidate]):
        new_domains = [set(d) for d in domains]
        new_domains[candidate] = {value}
        new_assigned = dict(assigned)
        new_assigned[candidate] = value
        if not _prune_edges(new_domains, edges):
            continue
        if not _prune_resources(new_domains, new_assigned, ops, ii):
            continue
        result = _backtrack(new_domains, new_assigned, edges, ops, ii)
        if result is not None:
            return result
    return None


def solve_fixed_ii(problem: Problem, ii: int) -> dict[str, int] | None:
    """在给定 II 下求可行起始拍；无解返回 None。"""
    n = len(problem.operations)
    idx = problem.op_index
    # 边编码为 (src 下标, dst 下标, distance, 约束常数 latency - distance*II)
    edges: list[tuple[int, int, int, int]] = []
    for edge in problem.dependences:
        latency = problem.edge_latency(edge)
        edges.append(
            (idx[edge.src], idx[edge.dst], edge.distance, latency - edge.distance * ii)
        )

    domains: list[set[int]] = [set(range(problem.window)) for _ in range(n)]
    if not _prune_edges(domains, edges):
        return None
    assigned: dict[int, int] = {}
    if not _prune_resources(domains, assigned, problem.operations, ii):
        return None
    raw = _backtrack(domains, assigned, edges, problem.operations, ii)
    if raw is None:
        return None
    # 防御性复核：完整约束再验一遍（返回空列表表示通过）
    solution = {problem.operations[i].name: base for i, base in raw.items()}
    if not verify_schedule(problem, ii, solution):
        return solution
    return None


def solve(problem: Problem) -> ScheduleResult:
    """在 [min_ii, max_ii] 内从小到大搜索最小可行 II 及具体排程。"""
    bounds = lower_bounds(problem)
    rec_mii = bounds["recurrence_mii"]
    res_mii = bounds["resource_mii"]
    lb = bounds["lower_bound_ii"]
    assert isinstance(rec_mii, int) and isinstance(res_mii, int) and isinstance(lb, int)

    if bounds["hard_infeasible"]:
        return ScheduleResult(
            feasible=False,
            lower_bound_ii=None,
            recurrence_mii=rec_mii,
            resource_mii=res_mii,
            reason="依赖图存在距离为 0 的环，数据依赖在任何 II 下都无法满足",
        )

    if lb > problem.max_ii:
        return ScheduleResult(
            feasible=False,
            lower_bound_ii=lb,
            recurrence_mii=rec_mii,
            resource_mii=res_mii,
            reason=f"下界 II>={lb} 已超过搜索上限 max_ii={problem.max_ii}",
        )

    for ii in range(max(lb, problem.min_ii), problem.max_ii + 1):
        solution = solve_fixed_ii(problem, ii)
        if solution is not None:
            return ScheduleResult(
                feasible=True,
                ii=ii,
                start_times=solution,
                lower_bound_ii=lb,
                recurrence_mii=rec_mii,
                resource_mii=res_mii,
            )

    return ScheduleResult(
        feasible=False,
        lower_bound_ii=lb,
        recurrence_mii=rec_mii,
        resource_mii=res_mii,
        reason=f"区间 [{problem.min_ii}, {problem.max_ii}] 内不存在满足窗口与资源约束的排程",
    )


# ---------------------------------------------------------------------------
# 独立校验与多迭代回放
# ---------------------------------------------------------------------------


def verify_schedule(problem: Problem, ii: int, start_times: dict[str, int]) -> list[str]:
    """对给定排程做完整约束复核，返回违规描述列表（空列表表示可行）。"""
    errors: list[str] = []
    idx = problem.op_index

    if set(start_times) != set(idx):
        errors.append("start_times 的操作集合与问题定义不一致")
        return errors
    for name, base in start_times.items():
        if not isinstance(base, int) or not (0 <= base < problem.window):
            errors.append(f"操作 {name} 的起始拍 {base} 超出窗口 [0, {problem.window})")
    if errors:
        return errors

    # 1. 依赖约束
    for edge in problem.dependences:
        s_src = start_times[edge.src]
        s_dst = start_times[edge.dst]
        latency = problem.edge_latency(edge)
        slack = s_dst - s_src + edge.distance * ii - latency
        if slack < 0:
            errors.append(
                f"依赖 {edge.src}->{edge.dst}(d={edge.distance}) 不满足: "
                f"slack={slack} < 0"
            )

    # 2. 资源模数占用
    occupancy: dict[tuple[object, int], int] = {}
    for op in problem.operations:
        base = start_times[op.name]
        for r in op.reservations:
            key = (r.unit, (base + r.offset) % ii)
            occupancy[key] = occupancy.get(key, 0) + 1
            if occupancy[key] > r.capacity:
                errors.append(
                    f"单元 {r.unit} 在模数槽 {key[1]} 上占用 {occupancy[key]} "
                    f"超过容量 {r.capacity}"
                )
    return errors


def _default_iteration_count(problem: Problem, ii: int) -> int:
    """默认展开迭代数：覆盖任意两段占用在绝对时间轴上首次碰撞所需的跨度。"""
    max_offset = 0
    for op in problem.operations:
        for r in op.reservations:
            max_offset = max(max_offset, r.offset)
    max_distance = max((e.distance for e in problem.dependences), default=0)
    # +3 的余量：覆盖窗口边界、隔代碰撞与首尾反馈的观察需求，至少回放 4 代
    return max(4, max_distance + 3, math.ceil(max_offset / ii) + 3)


def build_playback(
    problem: Problem,
    ii: int,
    start_times: dict[str, int],
    iterations: int | None = None,
) -> PlaybackReport:
    """把排程展开为多迭代绝对时间线并独立核对。

    iterations 为 None 时按最大占用偏移与依赖距离自动选取；回放会同时检查
    依赖（含循环首尾反馈）、窗口范围与逐拍资源碰撞（含隔代碰撞）。
    """
    if iterations is None:
        iterations = _default_iteration_count(problem, ii)
    if not isinstance(iterations, int) or iterations <= 0:
        raise ValueError("iterations 必须是正整数")

    violations = list(verify_schedule(problem, ii, start_times))
    iter_range = tuple(range(iterations))

    steps: list[PlaybackStep] = []
    timeline: dict[object, dict[int, list[str]]] = {}

    for k in iter_range:
        for op in problem.operations:
            base = start_times[op.name]
            for r in op.reservations:
                t = base + k * ii + r.offset
                steps.append(
                    PlaybackStep(
                        iteration=k,
                        operation=op.name,
                        absolute_time=t,
                        unit=r.unit,
                        offset=r.offset,
                    )
                )
                timeline.setdefault(r.unit, {}).setdefault(t, []).append(
                    f"{op.name}#iter{k}+{r.offset}"
                )

    # 逐拍容量检查（绝对时间轴，天然覆盖跨周期尾与隔代碰撞）
    resource_timeline: dict[object, dict[int, tuple[str, ...]]] = {}
    cap_by_unit: dict[object, int] = {}
    for op in problem.operations:
        for r in op.reservations:
            cap_by_unit[r.unit] = r.capacity
    for unit, by_time in timeline.items():
        resource_timeline[unit] = {}
        for t, users in sorted(by_time.items()):
            resource_timeline[unit][t] = tuple(users)
            if len(users) > cap_by_unit[unit]:
                violations.append(
                    f"回放碰撞: 单元 {unit} 第 {t} 拍占用 {len(users)} 次，"
                    f"超过容量 {cap_by_unit[unit]}: {users}"
                )

    # 依赖在展开时间轴上的逐代检查（同迭代依赖与循环携带反馈分开核对）
    for k in iter_range:
        for edge in problem.dependences:
            src_iter = k - edge.distance
            if src_iter < 0:
                continue  # 序言之前的生产者不在回放范围内
            t_src = start_times[edge.src] + src_iter * ii
            t_dst = start_times[edge.dst] + k * ii
            latency = problem.edge_latency(edge)
            if t_dst - t_src < latency:
                violations.append(
                    f"回放依赖违规: iter{k} 的 {edge.dst}(t={t_dst}) 早于 "
                    f"iter{src_iter} 的 {edge.src}(t={t_src}) 就绪，需要 {latency} 拍"
                )

    steps.sort(key=lambda s: (s.absolute_time, s.iteration, s.operation, s.unit))
    return PlaybackReport(
        ii=ii,
        start_times=dict(start_times),
        iterations=iter_range,
        steps=tuple(steps),
        resource_timeline=resource_timeline,
        violations=tuple(violations),
        valid=not violations,
    )
