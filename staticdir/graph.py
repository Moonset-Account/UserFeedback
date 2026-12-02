"""3-均匀超图的剥离（peeling）与逆序赋值。

顶点编号取值范围为 ``[0, vertex_count)``，每条边是三元组
``(v0, v1, v2)``，三个顶点必须互不相同。
"""

from __future__ import annotations

from collections import deque
from typing import Sequence

# g 表中“尚未赋值”的哨兵值。槽位编号最大为 2**32-2（受磁盘格式限制），
# 因此该值不会与真实 g 值冲突。
UNASSIGNED = 0xFFFFFFFF


def _validate_triples(triples: Sequence[tuple[int, int, int]], vertex_count: int) -> None:
    for edge in triples:
        if len(edge) != 3:
            raise ValueError(f"每条边必须是三元组，得到: {edge!r}")
        v0, v1, v2 = edge
        for v in edge:
            if not isinstance(v, int) or isinstance(v, bool):
                raise ValueError(f"顶点编号必须是整数，得到: {v!r}")
            if not 0 <= v < vertex_count:
                raise ValueError(
                    f"顶点编号 {v} 越界，合法范围为 [0, {vertex_count})"
                )
        if v0 == v1 or v0 == v2 or v1 == v2:
            raise ValueError(f"一条边的三个顶点必须互不相同，得到: {edge!r}")


def peel_hypergraph(
    triples: Sequence[tuple[int, int, int]], vertex_count: int
) -> tuple[list[int], list[int]]:
    """剥离所有含度一顶点的边。

    返回 ``(removal_order, core)``：

    * ``removal_order``：被剥离边的索引，按剥离先后顺序排列；
    * ``core``：剥离结束后仍存活的边索引，即环核（2-核）边。

    环核中每个存活顶点的度数都不小于 2。
    """
    _validate_triples(triples, vertex_count)

    # 每个顶点当前关联的存活边索引。
    incident: list[list[int]] = [[] for _ in range(vertex_count)]
    # 每条边当前存活的顶点集合（用 bool 数组表示存活状态）。
    edge_alive: list[bool] = [True] * len(triples)
    degree: list[int] = [0] * vertex_count

    for edge_idx, (v0, v1, v2) in enumerate(triples):
        for v in (v0, v1, v2):
            incident[v].append(edge_idx)
            degree[v] += 1

    queue: deque[int] = deque(v for v in range(vertex_count) if degree[v] == 1)
    removal_order: list[int] = []

    while queue:
        v = queue.popleft()
        if degree[v] != 1:
            # 顶点可能在入队后被其他边的剥离连带降为 0 度，跳过过期项。
            continue
        edge_idx = next(e for e in incident[v] if edge_alive[e])
        edge_alive[edge_idx] = False
        removal_order.append(edge_idx)
        for u in triples[edge_idx]:
            degree[u] -= 1
            if degree[u] == 1:
                queue.append(u)

    core = [edge_idx for edge_idx, alive in enumerate(edge_alive) if alive]
    return removal_order, core


def peel_with_pivots(
    triples: Sequence[tuple[int, int, int]], vertex_count: int
) -> tuple[list[int], list[int], list[int], list[int]]:
    """剥离并同时记录每条被剥离边的枢轴顶点。

    返回 ``(removal_order, pivots, zero_fixed, core)``，其中 ``pivots[i]``
    是 ``removal_order[i]`` 这条边被剥离时触发剥离的度一顶点。

    当一条边同时带多个度一顶点时，枢轴之外的度一顶点在正向阶段就固定
    为 0：它们剥离后度数归零，再不会成为任何边的枢轴，预先固定可保证
    逆序赋值时每条边恰好只有一个未知量。
    """
    _validate_triples(triples, vertex_count)

    incident: list[list[int]] = [[] for _ in range(vertex_count)]
    edge_alive: list[bool] = [True] * len(triples)
    degree: list[int] = [0] * vertex_count

    for edge_idx, (v0, v1, v2) in enumerate(triples):
        for v in (v0, v1, v2):
            incident[v].append(edge_idx)
            degree[v] += 1

    queue: deque[int] = deque(v for v in range(vertex_count) if degree[v] == 1)
    removal_order: list[int] = []
    pivots: list[int] = []
    # 正向阶段预先固定为 0 的“多余度一顶点”。
    zero_fixed: set[int] = set()

    while queue:
        v = queue.popleft()
        if degree[v] != 1:
            continue
        edge_idx = next(e for e in incident[v] if edge_alive[e])
        edge_alive[edge_idx] = False
        removal_order.append(edge_idx)
        pivots.append(v)
        for u in triples[edge_idx]:
            if u == v:
                continue
            # 同为度一的顶点剥离后即变为 0 度，固定为 0 不影响其他边。
            if degree[u] == 1:
                zero_fixed.add(u)
        for u in triples[edge_idx]:
            degree[u] -= 1
            if degree[u] == 1:
                queue.append(u)

    core = [edge_idx for edge_idx, alive in enumerate(edge_alive) if alive]
    return removal_order, pivots, sorted(zero_fixed), core  # type: ignore[return-value]


def assign_g_values(
    triples: Sequence[tuple[int, int, int]],
    vertex_count: int,
    target_slots: Sequence[int],
    removal_order: Sequence[int],
    modulus: int,
    pivots: Sequence[int] | None = None,
    zero_fixed: Sequence[int] | None = None,
) -> list[int]:
    """按剥离顺序的逆序给顶点赋 g 值。

    对每条被剥离的边，正向剥离时记录的枢轴顶点（度一顶点）是逆序赋值时
    唯一尚未确定的顶点，其余两个顶点已由更晚剥离的边确定（或在正向阶段
    固定为 0）。由此求解枢轴值，使三值之和模 ``modulus`` 等于该边目标槽。

    若调用方不提供 ``pivots``，则回退到“每条边最后一个未赋值顶点作枢轴”
    的启发式，仅适用于剥离时每条边恰好只有一个度一顶点的图。

    返回长度为 ``vertex_count`` 的 g 值表（取值 ``[0, modulus)``，
    从未被任何边触及的顶点保持 :data:`UNASSIGNED`）。
    """
    _validate_triples(triples, vertex_count)
    if modulus <= 0:
        raise ValueError("modulus 必须为正整数")
    if len(target_slots) != len(triples):
        raise ValueError("target_slots 长度必须与边数一致")
    for slot in target_slots:
        if not 0 <= slot < modulus:
            raise ValueError(f"目标槽位 {slot} 超出模数范围 [0, {modulus})")
    if pivots is not None and len(pivots) != len(removal_order):
        raise ValueError("pivots 长度必须与 removal_order 一致")

    g: list[int] = [UNASSIGNED] * vertex_count
    if zero_fixed:
        for v in zero_fixed:
            g[v] = 0

    # 逆序处理：最后被剥离的边最先赋值。
    for step, edge_idx in enumerate(reversed(removal_order)):
        edge = triples[edge_idx]
        if pivots is not None:
            pivot = pivots[len(removal_order) - 1 - step]
            unknown = [v for v in edge if g[v] == UNASSIGNED]
            if pivot not in unknown:
                raise RuntimeError("枢轴顶点已被赋值，剥离记录与赋值顺序不一致")
            # 防御：除枢轴外若仍有未知顶点（理论上不会），先固定为 0。
            for v in unknown:
                if v != pivot:
                    g[v] = 0
        else:
            unknown = [v for v in edge if g[v] == UNASSIGNED]
            if not unknown:
                # 理论上不会发生：剥离边在处理时至少有一个枢轴顶点未赋值。
                raise RuntimeError("逆序赋值时发现边没有未赋值顶点，剥离顺序异常")
            pivot = unknown[-1]
            for v in unknown[:-1]:
                g[v] = 0
        known_sum = sum(g[v] for v in edge if v != pivot)
        g[pivot] = (int(target_slots[edge_idx]) - known_sum) % modulus

    return g
