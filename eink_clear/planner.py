"""最短耗时安全擦屏序列规划与序列复核。

搜索状态
--------
对每个电极组，只维护“当前所有候选初态经过同一擦屏序列后可能到达的状态
集合”（``frozenset``）。原因是：

* 所有组接收同一条指令序列，转移是确定的；
* 安全判据只依赖每个组的候选状态集合：集合内状态是否全白、是否同属一个
  公开键颜色等价类；
* 不同的历史词若得到相同的联合集合节点，对后续后缀完全等价，保留最小耗时
  前缀即可。

题面规模下节点数上界为 ``∏_g 2^{n_g} ≤ 64^3 = 262144``（``n_g ≤ 6``，
组数 ≤ 3），边数为节点数乘指令数，Dijkstra 很快。指令耗时均为正整数，
用堆实现加权最短路；第一个弹出的目标节点即全局总耗时最短解。图有限，
堆耗尽仍无目标即可判定无解。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from .automata import equivalence_map
from .model import PanelProblem, SpecError

#: 搜索节点：第 g 项是第 g 组当前候选状态的 frozenset。
SearchNode = tuple[frozenset[str], ...]


@dataclass(frozen=True)
class ClearanceResult:
    """``find_clearance`` 的结果。

    Attributes
    ----------
    ok:
        是否找到安全序列。
    actions:
        最优擦屏指令名元组；无解时为空元组。空元组也可能是合法最优解
        （初态本身已全部白且互相观察等价，此时耗时为 0）。
    cost:
        最优总耗时；无解为 ``None``。
    explored_nodes:
        Dijkstra 实际弹出并检查过的节点数。
    reachable_nodes:
        搜索过程中进入距离表的全部可达节点数（含被更优前缀更新的节点）。
    reason:
        人类可读的结论说明（中文）。
    """

    ok: bool
    actions: tuple[str, ...]
    cost: int | None
    explored_nodes: int
    reachable_nodes: int = 0
    reason: str = ""


@dataclass(frozen=True)
class SafetyReport:
    """``evaluate_sequence`` 对一串擦屏动作的独立复核结果。"""

    safe: bool
    actions: tuple[str, ...]
    cost: int
    #: 对每种列出的整屏初态施加该序列后，各组的具体状态（与 initial_states 同序）。
    final_states: tuple[tuple[str, ...], ...]
    #: 每个组的候选终态是否全部为该组白色读数。
    white_ok: tuple[bool, ...]
    #: 每个组的候选终态是否全部属于同一个公开键颜色等价类。
    equivalent_ok: tuple[bool, ...]
    reasons: tuple[str, ...]


def evaluate_sequence(
    problem: PanelProblem, actions: tuple[str, ...] | list[str]
) -> SafetyReport:
    """按题面条件逐初态、逐组模拟并复核给定擦屏序列。

    与 :func:`find_clearance` 的集合搜索相互独立（这里保留每种整屏初态的
    具体轨迹），可用于验证求解器输出。含未声明指令时抛 :class:`SpecError`。
    """
    word = tuple(actions)
    costs = problem.command_costs
    unknown = [name for name in word if name not in costs]
    if unknown:
        raise SpecError(f"擦屏序列含规格未声明的指令: {unknown!r}")

    total_cost = sum(costs[name] for name in word)
    equiv_maps = [
        equivalence_map(group, problem.page_keys) for group in problem.groups
    ]

    final_states: list[tuple[str, ...]] = []
    for initial in problem.initial_states:
        current = list(initial)
        for action in word:
            for group_index, group in enumerate(problem.groups):
                current[group_index] = group.erase[action][current[group_index]]
        final_states.append(tuple(current))

    white_ok: list[bool] = []
    equivalent_ok: list[bool] = []
    reasons: list[str] = []

    for group_index, group in enumerate(problem.groups):
        final_group_states = [final[group_index] for final in final_states]
        all_white = all(
            group.colors[state] == group.white_color
            for state in final_group_states
        )
        same_equivalence = len(
            {equiv_maps[group_index][state] for state in final_group_states}
        ) == 1
        white_ok.append(all_white)
        equivalent_ok.append(same_equivalence)

        if not all_white:
            bad = sorted(
                {
                    f"{state}({group.colors[state]})"
                    for state in final_group_states
                    if group.colors[state] != group.white_color
                }
            )
            reasons.append(
                f"组 {group.name!r} 交接时存在非白色读数状态: {bad}"
            )
        if not same_equivalence:
            classes = sorted(
                {equiv_maps[group_index][state] for state in final_group_states}
            )
            reasons.append(
                f"组 {group.name!r} 的候选终态 {sorted(set(final_group_states))} "
                f"分属公开键颜色等价类 {classes}，连续翻页后颜色可能依赖原初态"
            )

    safe = all(white_ok) and all(equivalent_ok)
    if safe:
        reasons = (
            f"序列 {word!r} 总耗时 {total_cost}：各组交接全白，且所有候选终态在"
            "公开翻页键下颜色行为等价。",
        )
    return SafetyReport(
        safe=safe,
        actions=word,
        cost=total_cost,
        final_states=tuple(final_states),
        white_ok=tuple(white_ok),
        equivalent_ok=tuple(equivalent_ok),
        reasons=tuple(reasons),
    )


def is_safe_sequence(
    problem: PanelProblem, actions: tuple[str, ...] | list[str]
) -> bool:
    """判断给定擦屏序列是否满足全部交接安全条件。"""
    return evaluate_sequence(problem, actions).safe


def _reconstruct_path(
    parent: dict[SearchNode, tuple[SearchNode, str]], goal: SearchNode
) -> tuple[str, ...]:
    reversed_actions: list[str] = []
    current = goal
    while current in parent:
        previous_node, action = parent[current]
        reversed_actions.append(action)
        current = previous_node
    reversed_actions.reverse()
    return tuple(reversed_actions)


def find_clearance(problem: PanelProblem) -> ClearanceResult:
    """求最短总耗时的安全擦屏序列；无解时返回 ``ok=False`` 的结果。

    最优性由加权 Dijkstra 保证（指令耗时为正整数），无解性由有限搜索图被
    完整穷尽保证。返回的序列已满足 :func:`evaluate_sequence` 的全部条件。
    """
    groups = problem.groups
    equiv_maps = [
        equivalence_map(group, problem.page_keys) for group in groups
    ]

    start: SearchNode = tuple(
        frozenset(initial[group_index] for initial in problem.initial_states)
        for group_index in range(len(groups))
    )

    def is_goal(node: SearchNode) -> bool:
        for group_index, group in enumerate(groups):
            candidates = node[group_index]
            if not candidates:
                return False
            if any(
                group.colors[state] != group.white_color for state in candidates
            ):
                return False
            class_ids = {
                equiv_maps[group_index][state] for state in candidates
            }
            if len(class_ids) != 1:
                return False
        return True

    if is_goal(start):
        return ClearanceResult(
            ok=True,
            actions=(),
            cost=0,
            explored_nodes=1,
            reachable_nodes=1,
            reason="列出的初态在不执行任何擦屏指令时已满足全白且翻页行为等价，"
            "空序列即为耗时 0 的最优解。",
        )

    distances: dict[SearchNode, int] = {start: 0}
    parent: dict[SearchNode, tuple[SearchNode, str]] = {}
    # 堆元素为 (累计耗时, 唯一序号, 节点)；唯一序号保证同耗时下不比较节点本身。
    heap: list[tuple[int, int, SearchNode]] = [(0, 0, start)]
    push_counter = 0
    explored = 0

    while heap:
        distance, _, node = heapq.heappop(heap)
        if distance != distances.get(node):
            continue  # 过期的松弛条目
        explored += 1

        if is_goal(node):
            actions = _reconstruct_path(parent, node)
            # 防御性自校验：搜索判据与独立复核必须一致。
            report = evaluate_sequence(problem, actions)
            if not report.safe or report.cost != distance:  # pragma: no cover
                raise RuntimeError(
                    f"内部错误：求解路径 {actions!r} 未通过独立复核 "
                    f"(report={report})"
                )
            return ClearanceResult(
                ok=True,
                actions=actions,
                cost=distance,
                explored_nodes=explored,
                reachable_nodes=len(distances),
                reason=(
                    f"找到最短耗时擦屏序列 {actions!r}，总耗时 {distance}；"
                    "序列结束后各组对全部列出初态全白且公开翻页颜色行为等价。"
                ),
            )

        for command in problem.commands:
            next_node: SearchNode = tuple(
                frozenset(
                    group.erase[command.name][state]
                    for state in node[group_index]
                )
                for group_index, group in enumerate(groups)
            )
            next_distance = distance + command.cost
            old_distance = distances.get(next_node)
            if old_distance is None or next_distance < old_distance:
                distances[next_node] = next_distance
                parent[next_node] = (node, command.name)
                push_counter += 1
                heapq.heappush(
                    heap, (next_distance, push_counter, next_node)
                )

    return ClearanceResult(
        ok=False,
        actions=(),
        cost=None,
        explored_nodes=explored,
        reachable_nodes=len(distances),
        reason=(
            "已穷尽全部有限状态组合，不存在能使所有列出初态在交接时各组全白、"
            "且此后公开翻页颜色行为与原初态无关的擦屏序列。"
        ),
    )
