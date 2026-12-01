"""Weighted implicit-conversion graph with numbered deterministic tie-breaks.

A :class:`ConversionGraph` is a directed weighted graph over *concrete*
types (scalars and array types alike).  Edges are implicit conversion rules
with a non-negative cost, e.g. ``int -> float`` cost ``1``.

Path selection
--------------
For a requested ``src -> dst`` conversion the resolver needs the minimum
total cost path.  When several paths have the same minimum cost
("equivalent conversion paths"), the path is chosen deterministically by
**numbering**: every edge has an integer number (explicit ``number=...`` or
its 1-based declaration order), and equal-cost paths are compared by the
lexicographic tuple of their edge numbers.  The chosen
:class:`ConversionPath` is returned to the caller so the exact route is
part of the resolution report.

The graph is intentionally small and fully in-memory; there is no network or
persistence.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from heapq import heappop, heappush
from itertools import count
from typing import Any, Iterable, Union

from .errors import GraphError
from .types import Type, is_concrete, parse_type, type_key


@dataclass(frozen=True)
class ConversionEdge:
    """One directed conversion rule ``src -> dst`` with ``cost`` and number."""

    src: Type
    dst: Type
    cost: Any
    number: int | None = None


@dataclass(frozen=True)
class ConversionPath:
    """A concrete route through a :class:`ConversionGraph`."""

    src: Type
    dst: Type
    edges: tuple[ConversionEdge, ...] = ()

    @property
    def cost(self) -> Any:
        return sum((edge.cost for edge in self.edges), 0)

    @property
    def numbers(self) -> tuple[int, ...]:
        """Edge numbers along the path in traversal order."""
        return tuple(edge.number for edge in self.edges if edge.number is not None)

    @property
    def is_identity(self) -> bool:
        return len(self.edges) == 0

    def render(self) -> str:
        if not self.edges:
            return f"{type_key(self.src)} (identity)"
        parts = [type_key(self.src)]
        for edge in self.edges:
            parts.append(f"--#{edge.number}({edge.cost})--> {type_key(edge.dst)}")
        return " ".join(parts)


EdgeLike = Union[ConversionEdge, tuple]


def _as_type(value: Any) -> Type:
    if isinstance(value, Type):
        return value
    if isinstance(value, str):
        return parse_type(value)
    raise GraphError(f"conversion endpoint must be a Type or type string, got {value!r}")


class ConversionGraph:
    """Directed weighted conversion graph over concrete types."""

    def __init__(self, edges: Iterable[EdgeLike] = ()):
        self._edges: list[ConversionEdge] = []
        self._adj: dict[Type, list[ConversionEdge]] = {}
        self._numbers: set[int] = set()
        auto_number = 0

        for raw in edges:
            edge = self._coerce_edge(raw)
            if edge.number is None:
                auto_number += 1
                number = auto_number
                edge = replace(edge, number=number)
            else:
                number = edge.number
                if isinstance(number, bool) or not isinstance(number, int):
                    raise GraphError(f"edge number must be an int, got {number!r}")
            if number in self._numbers:
                raise GraphError(f"duplicate conversion edge number {number}")
            if not isinstance(edge.cost, (int, float)) or isinstance(edge.cost, bool):
                raise GraphError(f"conversion cost must be a number, got {edge.cost!r}")
            if edge.cost < 0:
                raise GraphError(
                    f"conversion cost must be non-negative for {type_key(edge.src)} -> "
                    f"{type_key(edge.dst)}"
                )
            if not is_concrete(edge.src) or not is_concrete(edge.dst):
                raise GraphError(
                    "conversion edges may only connect concrete types "
                    f"(no type variables): {edge.src} -> {edge.dst}"
                )

            self._numbers.add(number)
            self._edges.append(edge)
            self._adj.setdefault(edge.src, []).append(edge)

    @staticmethod
    def _coerce_edge(raw: EdgeLike) -> ConversionEdge:
        if isinstance(raw, ConversionEdge):
            return raw
        if isinstance(raw, (tuple, list)):
            if len(raw) == 3:
                src, dst, cost = raw
                number = None
            elif len(raw) == 4:
                src, dst, cost, number = raw
            else:
                raise GraphError(
                    "edge tuple must be (src, dst, cost) or (src, dst, cost, number), "
                    f"got {raw!r}"
                )
            return ConversionEdge(_as_type(src), _as_type(dst), cost, number)
        raise GraphError(f"unsupported edge specification: {raw!r}")

    @classmethod
    def from_rules(cls, rules: Iterable[tuple[Any, Any, Any] | tuple[Any, Any, Any, int]]) -> "ConversionGraph":
        """Build a graph from tuple rules, parsing string type endpoints."""
        return cls(list(rules))

    @property
    def edges(self) -> tuple[ConversionEdge, ...]:
        return tuple(self._edges)

    @property
    def numbers(self) -> tuple[int, ...]:
        return tuple(sorted(self._numbers))

    def outgoing(self, src: Type) -> tuple[ConversionEdge, ...]:
        return tuple(self._adj.get(src, ()))

    def has_path(self, src: Type, dst: Type) -> bool:
        return self.shortest_path(src, dst) is not None

    def shortest_path(self, src: Any, dst: Any) -> ConversionPath | None:
        """Return the minimum-cost path, tie-broken by edge-number sequence.

        Returns an empty :class:`ConversionPath` (cost ``0``) when
        ``src == dst``, and ``None`` when no route exists.
        """
        src_t = _as_type(src)
        dst_t = _as_type(dst)
        if src_t == dst_t:
            return ConversionPath(src_t, dst_t, ())

        # best[node] = (total_cost, tuple_of_edge_numbers) for the winning
        # label; parent reconstructs the chosen edges.
        best: dict[Type, tuple[Any, tuple[int, ...]]] = {src_t: (0, ())}
        parent: dict[Type, tuple[Type, ConversionEdge]] = {}
        tie_counter = count()
        heap: list[tuple[Any, tuple[int, ...], int, Type]] = [(0, (), next(tie_counter), src_t)]

        while heap:
            cost, seq, _tie, node = heappop(heap)
            current = best.get(node)
            if current is None or (cost, seq) != current:
                continue  # stale heap entry
            if node == dst_t:
                return self._reconstruct(src_t, dst_t, parent)

            for edge in self._adj.get(node, ()):
                new_cost = cost + edge.cost
                new_seq = seq + (edge.number,)  # type: ignore[operator]
                label = (new_cost, new_seq)
                old = best.get(edge.dst)
                if old is None or label < old:
                    best[edge.dst] = label
                    parent[edge.dst] = (node, edge)
                    heappush(heap, (new_cost, new_seq, next(tie_counter), edge.dst))

        return None

    @staticmethod
    def _reconstruct(
        src: Type,
        dst: Type,
        parent: dict[Type, tuple[Type, ConversionEdge]],
    ) -> ConversionPath:
        edges: list[ConversionEdge] = []
        node = dst
        while node != src:
            prev, edge = parent[node]
            edges.append(edge)
            node = prev
        edges.reverse()
        return ConversionPath(src, dst, tuple(edges))

    def min_cost(self, src: Any, dst: Any) -> Any | None:
        path = self.shortest_path(src, dst)
        return None if path is None else path.cost

    def all_min_cost_paths(self, src: Any, dst: Any) -> tuple[ConversionPath, ...]:
        """Enumerate all *simple* minimum-cost paths, sorted by number tuple.

        This inspection helper is useful for tests that want to prove the
        numbering tie-break selects one route among several equivalent ones.
        """
        src_t = _as_type(src)
        dst_t = _as_type(dst)
        if src_t == dst_t:
            return (ConversionPath(src_t, dst_t, ()),)

        dist = self._dijkstra_cost(src_t)
        target = dist.get(dst_t)
        if target is None:
            return ()

        results: list[ConversionPath] = []

        def dfs(node: Type, edges: list[ConversionEdge], cost: Any, visited: set[Type]) -> None:
            if cost > target:
                return
            if node == dst_t:
                if cost == target:
                    results.append(ConversionPath(src_t, dst_t, tuple(edges)))
                return
            for edge in self._adj.get(node, ()):
                if edge.dst in visited:
                    continue  # simple paths only
                visited.add(edge.dst)
                edges.append(edge)
                dfs(edge.dst, edges, cost + edge.cost, visited)
                edges.pop()
                visited.remove(edge.dst)

        dfs(src_t, [], 0, {src_t})
        return tuple(sorted(results, key=lambda p: p.numbers))

    def _dijkstra_cost(self, src: Type) -> dict[Type, Any]:
        dist: dict[Type, Any] = {src: 0}
        tie_counter = count()
        heap: list[tuple[Any, int, Type]] = [(0, next(tie_counter), src)]
        while heap:
            cost, _tie, node = heappop(heap)
            if cost != dist.get(node):
                continue
            for edge in self._adj.get(node, ()):
                new_cost = cost + edge.cost
                if new_cost < dist.get(edge.dst, float("inf")):
                    dist[edge.dst] = new_cost
                    heappush(heap, (new_cost, next(tie_counter), edge.dst))
        return dist
