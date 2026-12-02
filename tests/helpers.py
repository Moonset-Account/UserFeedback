"""测试公共辅助：独立于引擎实现的见证/路径校验与参考解。"""

from __future__ import annotations

from typing import Any, Optional

from batchsp.graph import Graph
from batchsp.shortest_path import (
    FINITE,
    UNBOUNDED,
    UNREACHABLE,
    Solution,
)


def path_weight(graph: Graph, vertices: tuple[Any, ...], edges: tuple[Any, ...]) -> int:
    assert len(vertices) == len(edges) + 1
    total = 0
    for i, eid in enumerate(edges):
        e = graph.edge(eid)
        assert e.src == vertices[i]
        assert e.dst == vertices[i + 1]
        total += e.weight
    return total


def assert_witness(graph: Graph, source: Any, vertex: Any, witness) -> None:
    """校验无界点见证的全部结构条件。"""
    cv, ce = witness.cycle_vertices, witness.cycle_edges
    assert len(cv) == len(ce)
    assert len(cv) >= 1
    # 环边闭合且权重严格为负。
    assert witness.cycle_weight == path_weight(
        graph, cv + (cv[0],), ce
    ) or len(cv) == 1  # 自环在下面单独校验
    if len(cv) == 1:
        e = graph.edge(ce[0])
        assert e.src == cv[0] and e.dst == cv[0]
        assert witness.cycle_weight == e.weight
    assert witness.cycle_weight < 0

    # 源 -> 环首 是真实路径。
    sv, se = witness.source_path_vertices, witness.source_path_edges
    assert sv[0] == source and sv[-1] == cv[0]
    path_weight(graph, sv, se)

    # 环首 -> 该点 是真实路径（该点在环上时为空 tail）。
    tv, te = witness.tail_vertices, witness.tail_edges
    assert tv[0] == cv[0] and tv[-1] == vertex
    path_weight(graph, tv, te)


def assert_solution_valid(graph: Graph, source: Any, sol: Solution) -> None:
    """对任意解做与实现无关的完整结构校验。"""
    assert set(sol.results) == set(graph.vertices)
    for v in graph.vertices:
        r = sol.result_of(v)
        assert r.vertex == v
        if r.kind == FINITE:
            assert isinstance(r.distance, int)
            assert r.path_vertices[0] == source
            assert r.path_vertices[-1] == v
            assert path_weight(graph, r.path_vertices, r.path_edges) == r.distance
            assert r.witness is None
        elif r.kind == UNBOUNDED:
            assert r.distance is None
            assert_witness(graph, source, v, r.witness)
        else:
            assert r.kind == UNREACHABLE
            assert r.distance is None and r.witness is None


def reference_classify(
    graph: Graph, source: Any
) -> dict[Any, tuple[str, Optional[int]]]:
    """独立参考实现：教科书同步 Bellman-Ford + 前向可达。

    返回 ``顶点 -> (kind, 有限距离或 None)``。与引擎使用同样的 n 轮
    松弛约定（超步 0 自举 + 超步 1..n 松弛）。
    """
    dist: dict[Any, Optional[int]] = {v: None for v in graph.vertices}
    dist[source] = 0
    for _ in range(len(graph)):
        nd = dict(dist)
        for e in graph.edges:
            if dist[e.src] is not None:
                cand = dist[e.src] + e.weight
                if nd[e.dst] is None or cand < nd[e.dst]:
                    nd[e.dst] = cand
        dist = nd

    seeds = {
        e.dst
        for e in graph.edges
        if dist[e.src] is not None
        and (dist[e.dst] is None or dist[e.src] + e.weight < dist[e.dst])
    }
    tainted = _fwd(graph, seeds)
    out: dict[Any, tuple[str, Optional[int]]] = {}
    for v in graph.vertices:
        if v in tainted:
            out[v] = (UNBOUNDED, None)
        elif dist[v] is None:
            out[v] = (UNREACHABLE, None)
        else:
            out[v] = (FINITE, dist[v])
    return out


def assert_matches_reference(
    graph: Graph, source: Any, sol: Solution
) -> None:
    ref = reference_classify(graph, source)
    for v in graph.vertices:
        kind, dist = ref[v]
        r = sol.result_of(v)
        assert r.kind == kind, (v, r.kind, kind)
        if kind == FINITE:
            assert r.distance == dist


def _fwd(graph: Graph, starts: set[Any]) -> set[Any]:
    seen = set(starts)
    queue = list(starts)
    i = 0
    while i < len(queue):
        u = queue[i]
        i += 1
        for e in graph.outgoing(u):
            if e.dst not in seen:
                seen.add(e.dst)
                queue.append(e.dst)
    return seen
