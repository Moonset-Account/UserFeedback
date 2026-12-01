"""Integer Simple Temporal Problem (difference constraints) engine.

Every constraint compiled by :mod:`forensic_ts.solver` is of the form::

    x_a - x_b <= c

which is represented as a directed edge ``b -> a`` with integer weight ``c``
(the equivalent reading is ``x_a <= x_b + c``).  Unary bounds ``lo <= x <= hi``
are expressed against a special constant node ``Z`` fixed at zero.

Feasibility of an integer difference-constraint network is decided exactly by
all-pairs shortest paths (Floyd-Warshall): a negative cycle means no integer
(indeed no real) assignment exists.  When feasible, the Floyd distances give
tight bounds ``lb(x) = -D[x][Z]`` and ``ub(x) = D[Z][x]`` and the assignment
``x = D[Z][x]`` is a concrete integer witness.

The module is deliberately dependency-free and small (the evidence batches in
this domain have only dozens of variables).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

INF = 10**30


@dataclass(frozen=True)
class Edge:
    """A difference constraint ``dst - src <= weight``."""

    src: int
    dst: int
    weight: int
    tag: Any = None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Edge({self.src}->{self.dst}, w={self.weight}, tag={self.tag!r})"


@dataclass
class STPResult:
    feasible: bool
    n: int
    dist: List[List[int]]
    names: Dict[int, str]
    zero: int
    negative_cycle: Optional[List[Edge]] = None

    def bounds(self, node: int) -> Tuple[int, int]:
        """Tight inclusive ``[lb, ub]`` for variable ``node``."""
        if not self.feasible:
            raise ValueError("cannot read tight bounds from an infeasible network")
        lb = -self.dist[node][self.zero]
        ub = self.dist[self.zero][node]
        return lb, ub

    def witness_assignment(self) -> Dict[str, int]:
        """One integer assignment satisfying every edge (upper-tight potentials).

        Uses ``x_i = D[Z][i]`` which fixes the constant node Z at 0; requires
        finite Z->i distances (the compiler adds horizon edges to guarantee
        this for every variable).
        """
        if not self.feasible:
            raise ValueError("no witness for infeasible network")
        return {name: self.dist[self.zero][node] for node, name in self.names.items()}

    def lower_tight_assignment(self) -> Dict[str, int]:
        """Feasible integer assignment at the tight lower bounds ``x_i=-D[i][Z]``.

        For every edge ``u -> v`` of weight w (``x_v <= x_u + w``), Floyd's
        triangle inequality gives ``D[u][Z] <= w + D[v][Z]``, hence
        ``-D[v][Z] <= -D[u][Z] + w``: the assignment satisfies all edges and
        fixes Z to 0.  Values stay close to the evidence-derived lower bounds.
        """
        if not self.feasible:
            raise ValueError("no witness for infeasible network")
        out: Dict[str, int] = {}
        for node, name in self.names.items():
            d = self.dist[node][self.zero]
            if d >= INF // 2:
                raise ValueError(f"no finite lower bound for variable {name!r}")
            out[name] = -d
        return out


class DifferenceGraph:
    """Mutable builder for a difference-constraint network."""

    def __init__(self, variable_names: Sequence[str]):
        # The zero constant is node 0; user variables follow.
        self.zero = 0
        self.names: Dict[int, str] = {0: "<ZERO>"}
        self._index: Dict[str, int] = {"<ZERO>": 0}
        for name in variable_names:
            self.add_variable(name)
        self.edges: List[Edge] = []

    def add_variable(self, name: str) -> int:
        if name in self._index:
            return self._index[name]
        node = len(self.names)
        self._index[name] = node
        self.names[node] = name
        return node

    @property
    def n(self) -> int:
        return len(self.names)

    def node(self, name: str) -> int:
        return self._index[name]

    def add_diff(self, x: str | int, y: str | int, bound: int, tag: Any = None) -> Edge:
        """Add ``x - y <= bound`` (edge ``y -> x``)."""
        xi = self._as_node(x)
        yi = self._as_node(y)
        edge = Edge(src=yi, dst=xi, weight=int(bound), tag=tag)
        self.edges.append(edge)
        return edge

    def add_unary(self, x: str | int, lo: int, hi: int, tag: Any = None) -> None:
        """Add ``lo <= x <= hi`` against the fixed zero node."""
        xi = self._as_node(x)
        z = self.zero
        # x - Z <= hi  -> edge Z -> x, weight hi
        self.edges.append(Edge(src=z, dst=xi, weight=int(hi), tag=tag))
        # Z - x <= -lo -> edge x -> Z, weight -lo
        self.edges.append(Edge(src=xi, dst=z, weight=int(-int(lo)), tag=tag))

    def _as_node(self, value: str | int) -> int:
        if isinstance(value, int):
            return value
        return self.node(value)

    # ------------------------------------------------------------------ solve

    def floyd_warshall(self) -> STPResult:
        return self._floyd_on(list(self.edges))

    def floyd_without(self, predicate) -> STPResult:
        """Run Floyd-Warshall on edges for which ``predicate(edge)`` is false."""
        return self._floyd_on([e for e in self.edges if not predicate(e)])

    def _floyd_on(self, edges: List[Edge]) -> STPResult:
        n = self.n
        dist = [[INF] * n for _ in range(n)]
        nxt: List[List[Optional[int]]] = [[None] * n for _ in range(n)]
        for i in range(n):
            dist[i][i] = 0
        for e in edges:
            if e.weight < dist[e.src][e.dst]:
                dist[e.src][e.dst] = e.weight
                nxt[e.src][e.dst] = e.dst
            # Keep the first edge as the path pointer when weights tie; the
            # edge itself is recoverable separately via Bellman-Ford.
        for k in range(n):
            dk = dist[k]
            for i in range(n):
                dik = dist[i][k]
                if dik == INF:
                    continue
                di = dist[i]
                ni = nxt[i]
                for j in range(n):
                    dkj = dk[j]
                    if dkj == INF:
                        continue
                    cand = dik + dkj
                    if cand < di[j]:
                        di[j] = cand
                        ni[j] = ni[k] if ni[k] is not None else k

        feasible = all(dist[i][i] >= 0 for i in range(n))
        cycle = None
        if not feasible:
            cycle = self._extract_negative_cycle_bf(edges)
        return STPResult(
            feasible=feasible,
            n=n,
            dist=dist,
            names=dict(self.names),
            zero=self.zero,
            negative_cycle=cycle,
        )

    def is_feasible(self, extra_edges: Sequence[Edge] = ()) -> bool:
        """Fast feasibility check, optionally with temporary extra edges."""
        return self._edges_feasible(self.edges + list(extra_edges), self.n)

    def feasible_without(self, predicate) -> bool:
        """Feasibility after dropping edges for which ``predicate(edge)`` is true."""
        kept = [e for e in self.edges if not predicate(e)]
        return self._edges_feasible(kept, self.n)

    @staticmethod
    def _edges_feasible(edges: Sequence[Edge], n: int) -> bool:
        dist = [[INF] * n for _ in range(n)]
        for i in range(n):
            dist[i][i] = 0
        for e in edges:
            if e.weight < dist[e.src][e.dst]:
                dist[e.src][e.dst] = e.weight
        for k in range(n):
            for i in range(n):
                if dist[i][k] == INF:
                    continue
                for j in range(n):
                    if dist[k][j] == INF:
                        continue
                    cand = dist[i][k] + dist[k][j]
                    if cand < dist[i][j]:
                        dist[i][j] = cand
        return all(dist[i][i] >= 0 for i in range(n))

    def _extract_negative_cycle_bf(self, edges: Optional[List[Edge]] = None) -> Optional[List[Edge]]:
        """Bellman-Ford predecessor extraction of one negative cycle."""
        if edges is None:
            edges = self.edges
        n = self.n
        if n == 0 or not edges:
            return None
        # Super-source reachable everywhere: initialise every distance to 0
        # and relax all edges n times (equivalent to a virtual source).
        dist = [0] * n
        pred_edge: List[Optional[Edge]] = [None] * n
        updated_node: Optional[int] = None
        for _ in range(n):
            updated_node = None
            for e in edges:
                nd = dist[e.src] + e.weight
                if nd < dist[e.dst]:
                    dist[e.dst] = nd
                    pred_edge[e.dst] = e
                    updated_node = e.dst
        if updated_node is None:
            return None
        # Walk predecessors to a node lying on (or leading into) a cycle.
        cur = updated_node
        for _ in range(n):
            cur = pred_edge[cur].src if pred_edge[cur] is not None else cur  # type: ignore[union-attr]
        cycle_nodes = []
        seen: Dict[int, int] = {}
        node = cur
        while node not in seen:
            seen[node] = len(cycle_nodes)
            cycle_nodes.append(node)
            pe = pred_edge[node]
            if pe is None:
                return None
            node = pe.src
        cycle_start = seen[node]
        cycle_node_seq = cycle_nodes[cycle_start:]
        cycle_edges: List[Edge] = []
        # Rebuild edges along the cycle sequence.  For each cycle node v the
        # predecessor edge pred_edge[v] is the edge entering v from pred src.
        for v in cycle_node_seq:
            pe = pred_edge[v]
            if pe is None:
                return None
            cycle_edges.append(pe)
        return cycle_edges


def tight_bounds(result: STPResult, name: str, graph: DifferenceGraph) -> Tuple[int, int]:
    return result.bounds(graph.node(name))
