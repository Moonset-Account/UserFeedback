"""内存受限的公共表达式图规划器。

状态空间：每个相关节点 2 bit（ABSENT/MEMORY/DISK/BOTH），最多 10 个节点，
全局状态上限 4**10 ≈ 1.05e6。所有动作代价非负，使用 Dijkstra 求总耗时最小
的动作序列；等价最优解按 (累计代价, 入队次序) 稳定地任取一条。
"""

from __future__ import annotations

import heapq
from numbers import Real

from .model import (
    ABSENT,
    BOTH,
    COMPUTE,
    DISK,
    MEMORY,
    READ,
    RELEASE,
    SPILL,
    Action,
    Graph,
    PlanResult,
    StepRecord,
    status_name,
)

# 规划目标：
#   resident —— 结束时所有目标结果驻留内存（可被后续算子直接消费）；
#   written  —— 结束时所有目标结果在临时盘上各有一份（最终写出）。
GOAL_RESIDENT = "resident"
GOAL_WRITTEN = "written"
_GOALS = (GOAL_RESIDENT, GOAL_WRITTEN)


class PlanViolation(RuntimeError):
    """动作序列违反前置条件或突破内存上限（回放核验时抛出）。"""


def _check_memory_limit(memory_limit) -> float:
    if isinstance(memory_limit, bool) or not isinstance(memory_limit, Real):
        raise TypeError("memory_limit 必须是实数")
    memory_limit = float(memory_limit)
    if memory_limit < 0:
        raise ValueError("memory_limit 不能为负")
    return memory_limit


def _normalise_outputs(graph: Graph, outputs) -> tuple[str, ...]:
    if outputs is None:
        outputs = graph.node_names
    outputs = tuple(outputs)
    if len(set(outputs)) != len(outputs):
        raise ValueError("outputs 中存在重复节点")
    for name in outputs:
        if name not in graph:
            raise KeyError(f"outputs 引用了图中不存在的节点: {name}")
    return outputs


def _status(state: int, index: int) -> int:
    return (state >> (2 * index)) & 3


def _set_status(state: int, index: int, status: int) -> int:
    shift = 2 * index
    return (state & ~(3 << shift)) | (status << shift)


def _resident_size(state: int, sizes: list[float]) -> float:
    total = 0.0
    for index, size in enumerate(sizes):
        status = _status(state, index)
        if status == MEMORY or status == BOTH:
            total += size
    return total


def _structural_blocker(
    graph: Graph,
    relevant: frozenset[str],
    memory_limit: float,
    goal: str,
    outputs: tuple[str, ...],
) -> tuple[str, str] | None:
    """识别必然不可执行的结构性原因。

    1. resident 目标下，目标结果总大小超过内存上限；
    2. 某节点即使在最有利条件下（仅自身与全部父节点驻留）也无法计算。
    """
    if goal == GOAL_RESIDENT:
        output_total = sum(graph[name].size for name in outputs)
        if output_total > memory_limit + 1e-9:
            return (
                f"目标结果总大小 {output_total:g} 超过内存上限 {memory_limit:g}，"
                "无法同时驻留全部最终结果",
                "outputs",
            )

    for name in graph.topological_order:
        if name not in relevant:
            continue
        node = graph[name]
        required = node.size + sum(graph[p].size for p in node.parents)
        if required > memory_limit + 1e-9:
            parent_sizes = sum(graph[p].size for p in node.parents)
            return (
                f"节点 {name} 不可执行：计算时需要父结果 {parent_sizes:g} 与新结果 "
                f"{node.size:g} 同时驻留，共需 {required:g} > 内存上限 "
                f"{memory_limit:g}。这是容量不足导致的不可执行，与代价高低无关",
                name,
            )
    return None


def plan(
    graph: Graph,
    memory_limit,
    outputs=None,
    goal: str = GOAL_RESIDENT,
) -> PlanResult:
    """求总耗时最小的动作序列。

    参数
    ----
    graph:
        公共表达式 DAG。
    memory_limit:
        内存上限（非负实数）。compute 的瞬时驻留量与 read/spill/release
        之后的驻留量都不得超过该上限。
    outputs:
        必须最终得到的结果节点；默认为图中全部节点。
    goal:
        ``resident``（默认）要求结束时目标结果全部驻留内存；
        ``written`` 要求结束时目标结果在盘上各有一份。

    返回
    ----
    PlanResult。不可行时 ``feasible=False`` 且 ``reason``/``blocker`` 说明
    结构性原因；可行时 ``actions`` 为最优序列，``replay`` 为逐步回放记录。
    """
    if not isinstance(graph, Graph):
        raise TypeError("graph 必须是 Graph 实例")
    if len(graph) > 10:
        raise ValueError("规划器最多支持 10 个节点")
    memory_limit = _check_memory_limit(memory_limit)
    if goal not in _GOALS:
        raise ValueError(f"goal 必须是 {_GOALS} 之一，收到 {goal!r}")
    outputs = _normalise_outputs(graph, outputs)

    if not outputs:
        return PlanResult(
            feasible=True,
            actions=(),
            total_cost=0.0,
            memory_limit=memory_limit,
            goal=goal,
            outputs=(),
            replay=(),
        )

    relevant = graph.ancestors_of(outputs)
    names = [name for name in graph.node_names if name in relevant]
    indices = {name: i for i, name in enumerate(names)}
    sizes = [graph[name].size for name in names]
    n = len(names)

    blocker = _structural_blocker(graph, relevant, memory_limit, goal, outputs)
    if blocker is not None:
        reason, blocker_name = blocker
        return PlanResult(
            feasible=False,
            memory_limit=memory_limit,
            goal=goal,
            outputs=outputs,
            reason=reason,
            blocker=blocker_name,
        )

    # 预计算每个节点的父节点索引与动作代价，避免热路径反复查对象。
    parent_idx: list[tuple[int, ...]] = [
        tuple(indices[p] for p in graph[name].parents) for name in names
    ]
    exec_costs = [graph[name].exec_cost for name in names]
    write_costs = [graph[name].write_cost for name in names]
    read_costs = [graph[name].read_cost for name in names]

    def is_goal(state: int) -> bool:
        for name in outputs:
            status = _status(state, indices[name])
            if goal == GOAL_RESIDENT:
                if status not in (MEMORY, BOTH):
                    return False
            else:
                if status not in (DISK, BOTH):
                    return False
        return True

    # Dijkstra：dist 同时充当已闭合集合（弹出时再次校验）。
    dist: dict[int, float] = {0: 0.0}
    predecessor: dict[int, tuple[int, Action]] = {}
    counter = 0
    heap: list[tuple[float, int, int]] = [(0.0, counter, 0)]
    goal_state: int | None = None

    while heap:
        cur_dist, _, state = heapq.heappop(heap)
        if cur_dist != dist.get(state):
            continue
        if is_goal(state):
            goal_state = state
            break

        resident = _resident_size(state, sizes)

        for i in range(n):
            status = _status(state, i)
            size = sizes[i]

            if status == ABSENT:
                # compute：所有父结果与新结果同时在内存。
                needed = size
                parents_ok = True
                for p in parent_idx[i]:
                    p_status = _status(state, p)
                    if p_status not in (MEMORY, BOTH):
                        parents_ok = False
                        break
                if parents_ok and resident + needed <= memory_limit + 1e-9:
                    new_state = _set_status(state, i, MEMORY)
                    new_dist = cur_dist + exec_costs[i]
                    if new_dist < dist.get(new_state, float("inf")) - 1e-12:
                        dist[new_state] = new_dist
                        predecessor[new_state] = (
                            state,
                            Action(COMPUTE, names[i]),
                        )
                        counter += 1
                        heapq.heappush(heap, (new_dist, counter, new_state))

            elif status == MEMORY:
                # spill：内存 -> 内存+盘。
                new_state = _set_status(state, i, BOTH)
                new_dist = cur_dist + write_costs[i]
                if new_dist < dist.get(new_state, float("inf")) - 1e-12:
                    dist[new_state] = new_dist
                    predecessor[new_state] = (state, Action(SPILL, names[i]))
                    counter += 1
                    heapq.heappush(heap, (new_dist, counter, new_state))

                # release（无盘副本）：内存 -> 不存在。
                new_state = _set_status(state, i, ABSENT)
                if cur_dist < dist.get(new_state, float("inf")) - 1e-12:
                    dist[new_state] = cur_dist
                    predecessor[new_state] = (state, Action(RELEASE, names[i]))
                    counter += 1
                    heapq.heappush(heap, (cur_dist, counter, new_state))

            elif status == DISK:
                # read：盘 -> 内存+盘，受内存上限约束。
                if resident + size <= memory_limit + 1e-9:
                    new_state = _set_status(state, i, BOTH)
                    new_dist = cur_dist + read_costs[i]
                    if new_dist < dist.get(new_state, float("inf")) - 1e-12:
                        dist[new_state] = new_dist
                        predecessor[new_state] = (state, Action(READ, names[i]))
                        counter += 1
                        heapq.heappush(heap, (new_dist, counter, new_state))

            elif status == BOTH:
                # release（保留盘副本）：内存+盘 -> 盘。
                new_state = _set_status(state, i, DISK)
                if cur_dist < dist.get(new_state, float("inf")) - 1e-12:
                    dist[new_state] = cur_dist
                    predecessor[new_state] = (state, Action(RELEASE, names[i]))
                    counter += 1
                    heapq.heappush(heap, (cur_dist, counter, new_state))

    if goal_state is None:
        # 结构性预检通过却未到达目标：保留兜底诊断，正常情况下不会发生。
        return PlanResult(
            feasible=False,
            memory_limit=memory_limit,
            goal=goal,
            outputs=outputs,
            reason="状态空间搜索无法到达目标状态",
            blocker=None,
        )

    # 回溯最优路径。
    actions: list[Action] = []
    state = goal_state
    while state != 0:
        prev_state, action = predecessor[state]
        actions.append(action)
        state = prev_state
    actions.reverse()

    replay = replay_plan(graph, memory_limit, actions, outputs=outputs, goal=goal)
    total_cost = replay[-1].cumulative_cost if replay else 0.0
    return PlanResult(
        feasible=True,
        actions=tuple(actions),
        total_cost=total_cost,
        memory_limit=memory_limit,
        goal=goal,
        outputs=outputs,
        replay=tuple(replay),
    )


# ---------------------------------------------------------------------------
# 逐步回放核验
# ---------------------------------------------------------------------------


def replay_plan(
    graph: Graph,
    memory_limit,
    actions,
    outputs=None,
    goal: str = GOAL_RESIDENT,
) -> list[StepRecord]:
    """按动作序列逐步执行并核验驻留量，返回每一步的回放记录。

    任一前置条件不满足或驻留量突破内存上限时抛出 :class:`PlanViolation`。
    序列执行完毕后还会核验目标条件（resident / written）。
    """
    if not isinstance(graph, Graph):
        raise TypeError("graph 必须是 Graph 实例")
    memory_limit = _check_memory_limit(memory_limit)
    if goal not in _GOALS:
        raise ValueError(f"goal 必须是 {_GOALS} 之一，收到 {goal!r}")
    outputs = _normalise_outputs(graph, outputs)
    actions = list(actions)

    statuses: dict[str, int] = {name: ABSENT for name in graph.node_names}

    def resident_now() -> float:
        return sum(
            graph[name].size
            for name, st in statuses.items()
            if st in (MEMORY, BOTH)
        )

    records: list[StepRecord] = []
    cumulative = 0.0

    for index, action in enumerate(actions):
        if not isinstance(action, Action):
            raise PlanViolation(f"第 {index} 步不是 Action 实例: {action!r}")
        if action.node not in graph:
            raise PlanViolation(f"第 {index} 步引用未知节点 {action.node}")
        node = graph[action.node]
        before = tuple(
            name for name, st in statuses.items() if st in (MEMORY, BOTH)
        )
        before_resident = resident_now()
        st = statuses[action.node]
        step_cost = 0.0
        peak = before_resident

        if action.kind == COMPUTE:
            if st != ABSENT:
                raise PlanViolation(
                    f"第 {index} 步 compute({action.node}) 非法：节点状态为 "
                    f"{status_name(st)}，仅 absent 节点可计算"
                )
            for parent in node.parents:
                if statuses[parent] not in (MEMORY, BOTH):
                    raise PlanViolation(
                        f"第 {index} 步 compute({action.node}) 非法：父节点 "
                        f"{parent} 未驻留内存（状态 {status_name(statuses[parent])}）"
                    )
            peak = before_resident + node.size
            if peak > memory_limit + 1e-9:
                raise PlanViolation(
                    f"第 {index} 步 compute({action.node}) 突破内存上限："
                    f"需要驻留 {peak:g} > {memory_limit:g}"
                )
            statuses[action.node] = MEMORY
            step_cost = node.exec_cost

        elif action.kind == SPILL:
            if st not in (MEMORY, BOTH):
                raise PlanViolation(
                    f"第 {index} 步 spill({action.node}) 非法：节点未驻留内存"
                    f"（状态 {status_name(st)}）"
                )
            if resident_now() > memory_limit + 1e-9:  # 防御性检查
                raise PlanViolation(
                    f"第 {index} 步 spill 前驻留量已超过内存上限"
                )
            statuses[action.node] = BOTH
            step_cost = node.write_cost

        elif action.kind == READ:
            if st not in (DISK, BOTH):
                raise PlanViolation(
                    f"第 {index} 步 read({action.node}) 非法：盘上没有副本"
                    f"（状态 {status_name(st)}）"
                )
            if st == BOTH:
                raise PlanViolation(
                    f"第 {index} 步 read({action.node}) 非法：节点已驻留内存"
                )
            peak = before_resident + node.size
            if peak > memory_limit + 1e-9:
                raise PlanViolation(
                    f"第 {index} 步 read({action.node}) 突破内存上限："
                    f"需要驻留 {peak:g} > {memory_limit:g}"
                )
            statuses[action.node] = BOTH
            step_cost = node.read_cost

        elif action.kind == RELEASE:
            if st not in (MEMORY, BOTH):
                raise PlanViolation(
                    f"第 {index} 步 release({action.node}) 非法：节点未驻留内存"
                    f"（状态 {status_name(st)}）"
                )
            statuses[action.node] = DISK if st == BOTH else ABSENT

        else:
            raise PlanViolation(
                f"第 {index} 步动作类型未知: {action.kind!r}"
            )

        cumulative += step_cost
        after_resident = resident_now()
        if after_resident > memory_limit + 1e-9:
            raise PlanViolation(
                f"第 {index} 步执行后驻留量 {after_resident:g} 超过内存上限 "
                f"{memory_limit:g}"
            )
        records.append(
            StepRecord(
                index=index,
                action=action,
                resident_before=before,
                resident_after=tuple(
                    name for name, s in statuses.items() if s in (MEMORY, BOTH)
                ),
                peak_resident=peak,
                memory_limit=memory_limit,
                step_cost=step_cost,
                cumulative_cost=cumulative,
            )
        )

    for name in outputs:
        st = statuses[name]
        if goal == GOAL_RESIDENT and st not in (MEMORY, BOTH):
            raise PlanViolation(
                f"目标未满足：{name} 结束时状态为 {status_name(st)}，"
                "goal=resident 要求其驻留内存"
            )
        if goal == GOAL_WRITTEN and st not in (DISK, BOTH):
            raise PlanViolation(
                f"目标未满足：{name} 结束时状态为 {status_name(st)}，"
                "goal=written 要求盘上存在副本"
            )
    return records
