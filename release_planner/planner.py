"""规划核心：可互通副本组枚举、最短安全发布计划与回退校验。"""

from __future__ import annotations

from collections import deque
from itertools import product
from typing import Iterable

from .model import (
    CompatibilityMatrix,
    NoSafePlanError,
    PlanResult,
    PlanStep,
    ReadWriteRequirement,
    ReleaseProblem,
    RollbackStep,
)

State = tuple[str, ...]


def _interoperable(i: int, j: int, state: State, matrix: CompatibilityMatrix) -> bool:
    """两个在线副本是否互相可通：有方向矩阵的两个方向都必须放行。"""
    vi, vj = state[i], state[j]
    return matrix.allows(vi, vj) and matrix.allows(vj, vi)


def communicable_groups(
    state: State,
    matrix: CompatibilityMatrix,
    requirement: ReadWriteRequirement,
    offline: Iterable[int] = (),
) -> tuple[tuple[int, ...], ...]:
    """枚举当前在线副本中的全部极大双向连通团（可互通副本组）。

    只返回满足读写要求（最小规模、必含副本）的极大团，按下标字典序排列。
    候选组中每一对副本的 *两个* 通信方向都会被检查，因此三个版本两两
    部分兼容时，单凭新旧版本的一次放行无法让整个组通过。
    """
    offline_set = frozenset(offline)
    online = [i for i in range(len(state)) if i not in offline_set]

    required = requirement.required_replicas
    if any(r not in online for r in required):
        return ()

    # 无向兼容邻接：有方向矩阵要求双向允许才连边
    adjacency: dict[int, set[int]] = {i: set() for i in online}
    for pos, i in enumerate(online):
        for j in online[pos + 1 :]:
            if _interoperable(i, j, state, matrix):
                adjacency[i].add(j)
                adjacency[j].add(i)

    cliques: list[tuple[int, ...]] = []

    def bron_kerbosch(p: frozenset[int], r: frozenset[int], x: frozenset[int]) -> None:
        if not p and not x:
            if len(r) >= requirement.min_group_size and required <= r:
                cliques.append(tuple(sorted(r)))
            return
        # 带支点的 Bron-Kerbosch，减少递归分支
        union = p | x
        pivot = next(iter(union))
        for v in sorted(p - adjacency[pivot]):
            neigh = adjacency[v]
            bron_kerbosch(p & neigh, r | {v}, x & neigh)
            p = p - {v}
            x = x | {v}

    bron_kerbosch(frozenset(online), frozenset(), frozenset())
    return tuple(sorted(cliques))


def has_quorum(
    state: State,
    matrix: CompatibilityMatrix,
    requirement: ReadWriteRequirement,
    offline: Iterable[int] = (),
) -> bool:
    """当前（可能有副本离线的）局面是否满足读写条件。"""
    return bool(communicable_groups(state, matrix, requirement, offline))


def _safe_edges(
    problem: ReleaseProblem,
) -> tuple[dict[State, list[tuple[State, int, str, str]]], set[State], dict[State, list[tuple[int, ...]]]]:
    """枚举稳定状态空间及全部安全切换边。

    一条边安全当且仅当：

    1. 切换前的稳定状态自身满足读写条件；
    2. 被切换副本离线期间，其余在线副本仍满足读写条件；
    3. 切换后的稳定状态自身满足读写条件。

    返回 ``(前向图, 合法稳定状态集合, 每个状态的可用组)``。
    """
    n = problem.replica_count
    matrix = problem.matrix
    requirement = problem.requirement

    per_replica_versions: list[set[str]] = []
    for spec in problem.replicas:
        versions = {spec.initial_version}
        versions.update(v for edge in spec.upgrade_edges for v in edge)
        per_replica_versions.append(versions)

    all_states = [tuple(combo) for combo in product(*(sorted(v) for v in per_replica_versions))]

    groups_by_state: dict[State, list[tuple[int, ...]]] = {}
    valid_states: set[State] = set()
    for state in all_states:
        groups = communicable_groups(state, matrix, requirement)
        if groups:
            groups_by_state[state] = list(groups)
            valid_states.add(state)

    forward: dict[State, list[tuple[State, int, str, str]]] = {s: [] for s in valid_states}
    for state in valid_states:
        for replica in range(n):
            current = state[replica]
            for src, dst in problem.replicas[replica].upgrade_edges:
                if src != current or src == dst:
                    continue
                next_state = state[:replica] + (dst,) + state[replica + 1 :]
                if next_state not in valid_states:
                    continue
                # 离线期间的读写条件：切换中的副本暂时不可用
                if not has_quorum(state, matrix, requirement, offline=(replica,)):
                    continue
                forward[state].append((next_state, replica, src, dst))

    # 确定性：先按副本下标、再按 (源, 目标) 版本名字典序
    for state in forward:
        forward[state].sort(key=lambda edge: (edge[1], edge[2], edge[3], edge[0]))
    return forward, valid_states, groups_by_state


def _bfs_distances(
    forward: dict[State, list[tuple[State, int, str, str]]],
    sources: Iterable[State],
) -> dict[State, int]:
    """在给定（前向或反转）图上从多个源做 BFS，返回最短距离。"""
    distances: dict[State, int] = {}
    queue: deque[State] = deque()
    for source in sources:
        if source in forward and source not in distances:
            distances[source] = 0
            queue.append(source)
    while queue:
        state = queue.popleft()
        base = distances[state]
        for edge in forward[state]:
            nxt = edge[0]
            if nxt not in distances:
                distances[nxt] = base + 1
                queue.append(nxt)
    return distances


def _shortest_path(
    forward: dict[State, list[tuple[State, int, str, str]]],
    start: State,
    goal: State,
) -> list[tuple[State, int, str, str]]:
    """前向图上 start -> goal 的最短边序列（BFS，遇并列按确定性邻接顺序）。"""
    if start == goal:
        return []
    parents: dict[State, tuple[State, int, str, str]] = {}
    queue: deque[State] = deque([start])
    seen = {start}
    while queue:
        state = queue.popleft()
        for edge in forward[state]:
            nxt = edge[0]
            if nxt in seen:
                continue
            seen.add(nxt)
            parents[nxt] = (state, edge[1], edge[2], edge[3])
            if nxt == goal:
                queue.clear()
                break
            queue.append(nxt)
    if goal not in parents:
        raise NoSafePlanError(
            f"状态 {goal} 无法沿声明的有向边安全到达 {start}"
        )
    edges: list[tuple[State, int, str, str]] = []
    cur = goal
    while cur != start:
        parent, replica, src, dst = parents[cur]
        edges.append((cur, replica, src, dst))
        cur = parent
    edges.reverse()
    return edges


def plan_release(problem: ReleaseProblem) -> PlanResult:
    """求到目标版本组合的最短安全发布计划。

    找不到时抛出 :class:`NoSafePlanError`，具体区分：初始/目标/应急组合
    自身不满足读写条件、目标不可达、或某个必经稳定状态无法在限定步数内
    退回应急组合。
    """
    initial: State = tuple(spec.initial_version for spec in problem.replicas)
    target: State = problem.target_versions
    emergency: State = problem.emergency_versions
    matrix = problem.matrix
    requirement = problem.requirement

    forward, valid_states, groups_by_state = _safe_edges(problem)

    for label, state in (
        ("初始", initial),
        ("目标", target),
        ("应急", emergency),
    ):
        if state not in valid_states:
            raise NoSafePlanError(
                f"{label}版本组合 {list(state)} 自身不满足读写条件，"
                "不存在满足要求的可互通副本组"
            )

    # 在反转图上从应急组合做 BFS：得到每个稳定状态沿 *声明过的有向边*
    # 安全退回应急组合所需的最少切换次数。离线期间的安全性在边枚举时
    # 已经逐边校验，回退路径自动继承这些保证。
    reversed_graph: dict[State, list[tuple[State, int, str, str]]] = {s: [] for s in valid_states}
    for state, edges in forward.items():
        for nxt, replica, src, dst in edges:
            reversed_graph[nxt].append((state, replica, src, dst))
    rollback_distances = _bfs_distances(reversed_graph, [emergency])
    rollback_limit = problem.max_rollback_steps

    def rollback_ok(state: State) -> bool:
        distance = rollback_distances.get(state)
        return distance is not None and distance <= rollback_limit

    if not rollback_ok(initial):
        raise NoSafePlanError(
            f"初始状态在 {rollback_limit} 步内无法安全退回应急组合 "
            f"{list(emergency)}（最短需要 {rollback_distances.get(initial)} 步）"
        )

    # 主 BFS：只在“自身合法且回退达标”的稳定状态之间走安全边
    parents: dict[State, tuple[State, int, str, str]] = {}
    queue: deque[State] = deque([initial])
    seen = {initial}
    while queue:
        state = queue.popleft()
        if state == target:
            break
        for edge in forward[state]:
            nxt = edge[0]
            if nxt in seen or not rollback_ok(nxt):
                continue
            seen.add(nxt)
            parents[nxt] = (state, edge[1], edge[2], edge[3])
            queue.append(nxt)

    if target not in seen:
        if target not in rollback_distances:
            reason = "目标组合无法沿声明的有向边安全到达"
        elif rollback_distances[target] > rollback_limit:
            reason = (
                f"通往目标的安全状态中，至少有一个无法在 {rollback_limit} 步内"
                f"退回应急组合（目标自身最短回退需要 {rollback_distances[target]} 步）"
            )
        else:
            reason = "通往目标的路径上存在回退超步数的稳定状态"
        raise NoSafePlanError(reason)

    # 还原主路径上的边序列
    path_edges: list[tuple[State, int, str, str]] = []
    cur = target
    while cur != initial:
        parent, replica, src, dst = parents[cur]
        path_edges.append((cur, replica, src, dst))
        cur = parent
    path_edges.reverse()

    # 为每个稳定状态附上最短回退路径（同样经过离线切换、逐边安全校验）
    steps: list[PlanStep] = []
    states_on_path: list[State] = [initial]
    for edge in path_edges:
        states_on_path.append(edge[0])

    for index, state in enumerate(states_on_path):
        if index == 0:
            switch = None
            offline: tuple[int, ...] = ()
        else:
            _, replica, src, dst = path_edges[index - 1]
            switch = (replica, src, dst)
            offline = (replica,)
        rb_edges = _shortest_path(forward, state, emergency)
        rb_steps: list[RollbackStep] = []
        rb_current = state
        for _, replica, src, dst in rb_edges:
            rb_steps.append(
                RollbackStep(
                    replica=replica,
                    replica_name=problem.replicas[replica].name,
                    from_version=src,
                    to_version=dst,
                    offline_replicas=(replica,),
                    available_groups=tuple(
                        communicable_groups(
                            rb_current, matrix, requirement, offline=(replica,)
                        )
                    ),
                )
            )
            rb_current = rb_current[:replica] + (dst,) + rb_current[replica + 1 :]
        steps.append(
            PlanStep(
                index=index,
                versions=state,
                switch=switch,
                offline_replicas=offline,
                available_groups=tuple(groups_by_state[state]),
                rollback=tuple(rb_steps),
                rollback_distance=rollback_distances[state],
            )
        )

    return PlanResult(
        plan=tuple(steps),
        target_versions=target,
        emergency_versions=emergency,
        max_rollback_steps=rollback_limit,
    )
