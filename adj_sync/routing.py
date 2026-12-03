"""Tiny deterministic shortest-path helper used to show the edges returned by
the synchronization module are actually usable for route computation."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class RouteEdge:
    source: str
    target: str
    metric: int = 1


@dataclass
class RouteTable:
    source: str
    dist: dict[str, int] = field(default_factory=dict)
    next_hop: dict[str, str] = field(default_factory=dict)
    path: dict[str, list[str]] = field(default_factory=dict)

    def reachable(self, target: str) -> bool:
        return target in self.dist

    def as_rows(self) -> list[dict[str, object]]:
        rows = []
        for target in sorted(self.dist):
            rows.append(
                {
                    "target": target,
                    "cost": self.dist[target],
                    "next_hop": self.next_hop.get(target, "-"),
                    "path": "->".join(self.path.get(target, [target])),
                }
            )
        return rows


def spf(edges: Iterable[RouteEdge | tuple[str, str, int]], source: str) -> RouteTable:
    """Dijkstra over directed weighted edges.

    Ties are broken by node name so results are stable.  Only edges with a
    finite positive-ish metric participate; callers filter ``up`` state before
    passing edges in.
    """
    graph: dict[str, list[tuple[str, int]]] = {}
    nodes = {source}
    for edge in edges:
        if isinstance(edge, RouteEdge):
            u, v, w = edge.source, edge.target, edge.metric
        else:
            u, v, w = edge
        w = int(w)
        graph.setdefault(u, []).append((v, w))
        nodes.add(u)
        nodes.add(v)

    for u in graph:
        graph[u].sort(key=lambda x: (x[0], x[1]))

    dist: dict[str, int] = {source: 0}
    prev: dict[str, str] = {}
    heap: list[tuple[int, str]] = [(0, source)]
    while heap:
        d, u = heapq.heappop(heap)
        if d != dist.get(u):
            continue
        for v, w in graph.get(u, ()):  # type: ignore[arg-type]
            nd = d + w
            if nd < dist.get(v, 10**18):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))

    table = RouteTable(source=source, dist=dict(dist))
    for target in dist:
        if target == source:
            table.path[target] = [source]
            continue
        path = [target]
        cur = target
        while cur in prev:
            cur = prev[cur]
            path.append(cur)
        path.reverse()
        table.path[target] = path
        table.next_hop[target] = path[1] if len(path) > 1 else target
    return table
