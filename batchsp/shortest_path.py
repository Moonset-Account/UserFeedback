"""最终分类：有限代价 / 不可达 / 可降至任意负值。

理论依据（BSP 版 Bellman-Ford）：n 个顶点的图执行超步 0..n，其中
超步 1..n 恰好完成 n 轮整图松弛。第 n 轮仍能改进距离的顶点（“种子”）
必然可从某个可达负环到达；再沿图的正向边求一次可达闭包，即得到
全部无界点。

负环的具体见证不依赖任何前驱链：同步松弛多轮之后前驱关系不保证
构成最短路径树，链上可能出现图中不闭合的“环”；朴素 DFS 三色回边
在有向图上也会漏掉经同树跨边闭合的基本环。这里改用确定性正确的
结构方法——迭代式 Tarjan 求强连通分量，在每个非平凡 SCC 内以其
最小 id 顶点为根做加权 DFS 枚举基本环，保留权重和严格为负者
（平行边逐段取最便宜的一条作为见证边）。引擎种子集合做交叉校验：
每个第 n 轮仍在改进的顶点都必须落在某个负环的前向闭包内。

负环“上游”的顶点（源可达、但不在任何负环的下游）距离在第 n 轮前
早已收敛，不会进入种子集合，因此仍按有限点结算——这正是“上游或
隔壁分片不受该环影响的点仍要结算”的保证。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .engine import BarrierSnapshot, Engine
from .graph import Edge, Graph, PartitionMap
from .transport import ArrivalPolicy

FINITE = "finite"
UNREACHABLE = "unreachable"
UNBOUNDED = "unbounded"


@dataclass(frozen=True)
class NegativeCycleWitness:
    """无界点的具体见证：源可达的负环，且该点在环的下游。

    * ``cycle_vertices``/``cycle_edges`` 等长，边 i 为顶点 i -> 顶点 i+1
      （末条边指回环首顶点），``cycle_weight`` 为严格负的权重和；
    * ``source_path_vertices``/``source_path_edges`` 给出源到环首的真实路径；
    * ``tail_vertices``/``tail_edges`` 给出环首到该无界点的路径；
    * 该点本身在环上时，tail 为仅含自身的空路径。
    """

    cycle_vertices: tuple[Any, ...]
    cycle_edges: tuple[Any, ...]
    cycle_weight: int
    source_path_vertices: tuple[Any, ...]
    source_path_edges: tuple[Any, ...]
    tail_vertices: tuple[Any, ...]
    tail_edges: tuple[Any, ...]


@dataclass(frozen=True)
class VertexResult:
    """单点结算结果。

    * ``kind`` 为 :data:`FINITE` 时，``distance`` 为整数最短代价，
      ``path_vertices``/``path_edges`` 给出一条实际最短路（源到自身为空路径）；
    * ``kind`` 为 :data:`UNBOUNDED` 时，``witness`` 给出负环见证；
    * ``kind`` 为 :data:`UNREACHABLE` 时，其余字段均为 ``None``。
    """

    vertex: Any
    kind: str
    distance: Optional[int] = None
    path_vertices: Optional[tuple[Any, ...]] = None
    path_edges: Optional[tuple[Any, ...]] = None
    witness: Optional[NegativeCycleWitness] = None


@dataclass(frozen=True)
class Solution:
    """全图结算结果与产生它的最终屏障快照。"""

    results: dict[Any, VertexResult]
    snapshot: BarrierSnapshot

    def result_of(self, vertex: Any) -> VertexResult:
        return self.results[vertex]

    def kinds(self) -> dict[Any, str]:
        return {v: r.kind for v, r in self.results.items()}

    def finite_distances(self) -> dict[Any, int]:
        return {
            v: r.distance
            for v, r in self.results.items()
            if r.kind == FINITE
        }


# ---------------------------------------------------------------------- #
# 入口
# ---------------------------------------------------------------------- #
def solve(
    graph: Graph,
    partitions: PartitionMap,
    source: Any,
    arrival_policy: Optional[ArrivalPolicy] = None,
    max_supersteps: Optional[int] = None,
) -> Solution:
    """跑完整引擎并给出三分类结果。"""
    engine = Engine(graph, partitions, source, arrival_policy)
    engine.run(max_supersteps)
    return classify(engine)


def classify(engine: Engine) -> Solution:
    """对一个（通常已跑到轮数上限的）引擎做最终分类。"""
    graph = engine.graph
    n = len(graph)
    if engine.superstep < n + 1 and not engine.idle:
        raise RuntimeError(
            f"engine stopped after {engine.superstep} supersteps; need {n + 1} "
            "for a complete classification"
        )

    seeds = _last_round_improved(engine, n)
    cycles = _extract_cycles(graph, engine, seeds)
    cycle_vertices: set[Any] = set()
    for c in cycles:
        cycle_vertices.update(c)

    taint = _forward_reachable(graph, cycle_vertices)
    reachable = _forward_reachable(graph, {engine.source})

    # 一致性：被污染点必须都在源的下游；每个“可达但未被污染”的点
    # 都必须持有一份由前驱链支撑的有限距离（第 n 轮的污染性改进也会
    # 落进距离表，因此不能反过来把整张距离表当作有限点集合）。
    assert taint <= reachable, "negative cycle not reachable from source"
    finite_vertices = reachable - taint
    missing = finite_vertices - set(engine.distances)
    assert not missing, f"finite vertices lack a distance: {sorted(missing)}"

    # 每个负环一条源 -> 环首 的真实路径（BFS）。
    source_paths: dict[tuple[Any, ...], tuple[tuple[Any, ...], tuple[Any, ...]]] = {}
    for cyc in cycles:
        entry = cyc[0]
        sv, se = _bfs_path(graph, engine.source, entry)
        if sv is None:
            raise RuntimeError(f"cycle entry {entry!r} unreachable from source")
        source_paths[cyc] = (tuple(sv), tuple(se))

    results: dict[Any, VertexResult] = {}
    for v in graph.vertices:
        if v in taint:
            results[v] = VertexResult(
                vertex=v,
                kind=UNBOUNDED,
                witness=_build_witness(graph, engine, cycles, source_paths, v),
            )
        elif v in reachable:
            path_v, path_e = _pred_path(engine, v)
            distance = engine.distances[v]
            if _path_weight(graph, path_v, path_e) != distance:
                raise RuntimeError(f"reconstructed path to {v!r} has wrong weight")
            results[v] = VertexResult(
                vertex=v,
                kind=FINITE,
                distance=distance,
                path_vertices=tuple(path_v),
                path_edges=tuple(path_e),
            )
        else:
            results[v] = VertexResult(vertex=v, kind=UNREACHABLE)

    return Solution(results=results, snapshot=engine.snapshot())


# ---------------------------------------------------------------------- #
# 种子与负环抽取
# ---------------------------------------------------------------------- #
def _last_round_improved(engine: Engine, n: int) -> set[Any]:
    """第 n 轮（最后一轮松弛）改进过距离的顶点集合。"""
    if not engine.history:
        return set()
    last = engine.history[-1]
    if last["superstep"] != n:
        return set()  # 提前空闲停机：无负环可达点
    return set(last["updated"])


def _extract_cycles(
    graph: Graph, engine: Engine, seeds: set[Any]
) -> list[tuple[Any, ...]]:
    """枚举源可达的具体负环。

    方案（对有向图确定正确，不依赖前驱链成树）：

    1. 迭代式 Tarjan 求强连通分量；负环只能落在非平凡 SCC 内
       （单顶点 SCC 且无自环时无环）；
    2. 在每个候选 SCC 内做带环路径的加权 DFS，枚举基本环并保留
       权重和严格为负者（平行边逐段取最便宜的一条作为见证边）；
    3. 引擎第 n 轮种子集合做交叉校验：每个种子都必须被某个负环的
       前向闭包覆盖（BF 理论保证必然如此，失败即实现有 bug）。

    引擎/BF 的前驱指针都不能直接用来抽环：同步松弛多轮之后前驱
    关系不保证构成一棵最短路径树，链上可能出现图中不闭合的“环”。
    """
    reachable = _forward_reachable(graph, {engine.source})
    sccs = _tarjan_sccs(graph, reachable)

    cycles: list[tuple[Any, ...]] = []
    seen: set[tuple[Any, ...]] = set()
    for idx, comp in enumerate(sccs):
        comp_set = set(comp)
        nontrivial = len(comp) > 1 or any(
            e.dst == e.src for v in comp for e in graph.outgoing(v)
        )
        if not nontrivial:
            continue
        for cyc in _negative_cycles_in_scc(graph, comp_set):
            canonical = _canonical_cycle(cyc)
            if canonical in seen:
                continue
            options = _cycle_edge_options(graph, canonical)
            if options is None:
                continue
            _, weight = _cheapest_cycle_edges(options)
            if weight >= 0:
                raise RuntimeError(
                    f"cycle {canonical!r} reported negative but weighs {weight}"
                )
            seen.add(canonical)
            cycles.append(canonical)

    taint_from_cycles = _forward_reachable(
        graph, {v for c in cycles for v in c}
    )
    if not seeds <= taint_from_cycles:
        raise RuntimeError("some improvement seeds are not covered by a negative cycle")
    return cycles


def _tarjan_sccs(graph: Graph, vertices: set[Any]) -> list[list[Any]]:
    """迭代式 Tarjan 强连通分量（限定在 ``vertices`` 诱导子图上）。"""
    index_of: dict[Any, int] = {}
    low: dict[Any, int] = {}
    on_stack: set[Any] = set()
    stack: list[Any] = []
    sccs: list[list[Any]] = []
    counter = 0

    for root in graph.vertices:
        if root not in vertices or root in index_of:
            continue
        # 每帧为 (顶点, 下一条待看出边的下标)。
        work: list[tuple[Any, int]] = [(root, 0)]
        index_of[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            u, i = work[-1]
            outs = [e for e in graph.outgoing(u) if e.dst in vertices]
            if i < len(outs):
                work[-1] = (u, i + 1)
                w = outs[i].dst
                if w not in index_of:
                    index_of[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, 0))
                elif w in on_stack:
                    low[u] = min(low[u], index_of[w])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[u])
                if low[u] == index_of[u]:
                    comp: list[Any] = []
                    while True:
                        w = stack.pop()
                        on_stack.discard(w)
                        comp.append(w)
                        if w == u:
                            break
                    sccs.append(comp)
    return sccs


def _negative_cycles_in_scc(
    graph: Graph, comp: set[Any]
) -> list[tuple[Any, ...]]:
    """在一个 SCC 内枚举带严格负权的基本环（顶点序列）。

    Johnson 式逐根 DFS：按 id 升序依次以每个顶点 ``root`` 为根，
    DFS 只经过 id 不小于 root 的顶点，并把闭合边的目标限定为 root。
    于是每个基本环恰在其最小 id 顶点处被发现一次（含单顶点负自环），
    天然去重；环的权重随 DFS 路径即时累加，只保留严格为负者。
    """
    found: list[tuple[Any, ...]] = []
    for root in sorted(comp):
        stack: list[tuple[Any, int, list[Any]]] = [(root, 0, [root])]
        while stack:
            u, total, path = stack.pop()
            for e in graph.outgoing(u):
                if e.dst not in comp or e.dst < root:
                    continue
                if e.dst == root:
                    if total + e.weight < 0:
                        found.append(tuple(path))
                elif e.dst not in path:
                    stack.append(
                        (e.dst, total + e.weight, path + [e.dst])
                    )
    return found


def _canonical_cycle(cycle: tuple[Any, ...]) -> tuple[Any, ...]:
    """旋转环，使最小 id 顶点作为环首（环的方向保持不变）。"""
    head = min(range(len(cycle)), key=lambda i: cycle[i])
    return cycle[head:] + cycle[:head]


def _cycle_edge_options(
    graph: Graph, cycle_vertices: tuple[Any, ...]
) -> Optional[list[list[Edge]]]:
    """环上每段 (u -> 下一顶点) 的候选真实边；任一段无边则返回 None。"""
    options: list[list[Edge]] = []
    for i, u in enumerate(cycle_vertices):
        w = cycle_vertices[(i + 1) % len(cycle_vertices)]
        choices = [e for e in graph.outgoing(u) if e.dst == w]
        if not choices:
            return None
        options.append(choices)
    return options


def _cheapest_cycle_edges(
    edge_options: list[list[Edge]],
) -> tuple[tuple[Any, ...], int]:
    """平行边场景下逐段取最小权边，返回 (边 id 序列, 环权重和)。"""
    edges: list[Any] = []
    total = 0
    for choices in edge_options:
        best = min(choices, key=lambda e: (e.weight, e.edge_id))
        edges.append(best.edge_id)
        total += best.weight
    return tuple(edges), total


def _cycle_edges(graph: Graph, cycle_vertices: tuple[Any, ...]) -> tuple[Any, ...]:
    """取一个已验证环的具体边 id 序列（与抽取时同样的最便宜选边规则）。"""
    options = _cycle_edge_options(graph, cycle_vertices)
    if options is None:
        raise RuntimeError(f"cycle {cycle_vertices!r} is not closed in the graph")
    edges, _ = _cheapest_cycle_edges(options)
    return edges


# ---------------------------------------------------------------------- #
# 见证与路径
# ---------------------------------------------------------------------- #
def _build_witness(
    graph: Graph,
    engine: Engine,
    cycles: list[tuple[Any, ...]],
    source_paths: dict[
        tuple[Any, ...], tuple[tuple[Any, ...], tuple[Any, ...]]
    ],
    vertex: Any,
) -> NegativeCycleWitness:
    """选一个能到达该点的负环，拼出 源 -> 环 -> 点 的完整见证。"""
    for cyc in cycles:
        tail_v, tail_e = _bfs_path(graph, cyc[0], vertex)
        if tail_v is None:
            continue
        src_v, src_e = source_paths[cyc]
        cyc_edges = _cycle_edges(graph, cyc)
        cyc_weight = sum(graph.edge(eid).weight for eid in cyc_edges)
        return NegativeCycleWitness(
            cycle_vertices=cyc,
            cycle_edges=cyc_edges,
            cycle_weight=cyc_weight,
            source_path_vertices=src_v,
            source_path_edges=src_e,
            tail_vertices=tuple(tail_v),
            tail_edges=tuple(tail_e),
        )
    raise RuntimeError(f"no negative cycle witness found for {vertex!r}")


def _pred_path(
    engine: Engine, vertex: Any
) -> tuple[list[Any], list[Any]]:
    """沿前驱边链重建源到有限点的路径。"""
    if vertex == engine.source:
        return [engine.source], []
    edges: list[Any] = []
    vertices = [vertex]
    cur = vertex
    while cur != engine.source:
        eid = engine.pred_edge.get(cur)
        if eid is None:
            raise RuntimeError(f"broken predecessor chain at {cur!r}")
        edges.append(eid)
        cur = engine.graph.edge(eid).src
        vertices.append(cur)
    vertices.reverse()
    edges.reverse()
    return vertices, edges


def _bfs_path(
    graph: Graph, start: Any, goal: Any
) -> tuple[Optional[list[Any]], Optional[list[Any]]]:
    """无权 BFS 求 start -> goal 的一条真实路径（边数最少，确定）。"""
    if start == goal:
        return [start], []
    parent: dict[Any, tuple[Any, Any]] = {start: (None, None)}
    queue = [start]
    head = 0
    found = False
    while head < len(queue) and not found:
        u = queue[head]
        head += 1
        for e in graph.outgoing(u):
            if e.dst not in parent:
                parent[e.dst] = (u, e.edge_id)
                if e.dst == goal:
                    found = True
                    break
                queue.append(e.dst)
    if goal not in parent:
        return None, None
    vertices: list[Any] = []
    edges: list[Any] = []
    cur = goal
    while cur != start:
        vertices.append(cur)
        prev, eid = parent[cur]
        edges.append(eid)
        cur = prev
    vertices.append(start)
    vertices.reverse()
    edges.reverse()
    return vertices, edges


def _forward_reachable(graph: Graph, starts: set[Any]) -> set[Any]:
    seen = set(starts)
    queue = list(starts)
    head = 0
    while head < len(queue):
        u = queue[head]
        head += 1
        for e in graph.outgoing(u):
            if e.dst not in seen:
                seen.add(e.dst)
                queue.append(e.dst)
    return seen


def _path_weight(graph: Graph, vertices: list[Any], edges: list[Any]) -> int:
    if len(edges) != len(vertices) - 1:
        raise RuntimeError("malformed path")
    total = 0
    for i, eid in enumerate(edges):
        e = graph.edge(eid)
        if e.src != vertices[i] or e.dst != vertices[i + 1]:
            raise RuntimeError("path edge does not connect its endpoints")
        total += e.weight
    return total


