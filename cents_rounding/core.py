"""Exact controlled rounding of a department x resource-pool cost matrix.

The operator converts high-precision cost values to whole cents.  Every cell
is rounded to one of the two integers adjacent to its exact value (``floor``
or ``ceil``; negative values are handled by exact floor division, so e.g.
``-1.2`` has adjacent integers ``-2`` and ``-1``).

Callers may pin some row/column totals to finalized whole-cent values and lock
individual cells to a chosen cent value.  Every other row/column total may
only be one of the two integers adjacent to its exact aggregate.

Among all feasible roundings the operator first minimises the total absolute
rounding error and then, among the optimal set, returns the unique
lexicographically smallest assignment when cells are scanned in primary-key
order ``(row_pk, col_pk)``.

If a constraint set is infeasible (for example a locked cell contradicts a
finalized total), the operator returns a deletion-based minimal unsat core:
a small set of mutually conflicting marginal limits with their numeric bounds,
suitable for reconciliation.

Only the Python standard library is used and every decision is made with
``Fraction`` / arbitrary-precision integers (no floating point).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any, Mapping, Sequence

__all__ = [
    "ConflictItem",
    "RoundingResult",
    "round_cost_matrix",
    "round_records",
    "to_fraction",
]


# ---------------------------------------------------------------------------
# Exact numeric helpers
# ---------------------------------------------------------------------------


def to_fraction(value: Any) -> Fraction:
    """Convert int/str/Decimal/Fraction (and float via its shortest repr)
    to an exact ``Fraction``."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    if isinstance(value, bool):  # bool is a subclass of int
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        # Going through str() preserves the decimal the caller meant rather
        # than the binary approximation of the float literal.
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("numeric string is empty")
        return Fraction(text)
    raise TypeError(f"unsupported exact numeric value {type(value).__name__}: {value!r}")


def _as_whole_cents(value: Any, name: str) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    frac = to_fraction(value)
    if frac.denominator != 1:
        raise ValueError(f"{name} must be an integer number of cents, got {value!r}")
    return frac.numerator


def _sorted_keys(keys: Sequence[Any]) -> tuple[Any, ...]:
    try:
        return tuple(sorted(keys))
    except TypeError:
        # Heterogeneous key types (e.g. int and str): deterministic grouping.
        return tuple(sorted(keys, key=lambda k: (type(k).__name__, str(k))))


# ---------------------------------------------------------------------------
# Public result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConflictItem:
    """One marginal limit participating in an infeasibility conflict."""

    cid: str
    kind: str
    message: str
    limits: dict[str, Any] = field(default_factory=dict)
    row_key: Any = None
    col_key: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cid": self.cid,
            "kind": self.kind,
            "message": self.message,
            "limits": self.limits,
            "row_key": self.row_key,
            "col_key": self.col_key,
        }


@dataclass
class RoundingResult:
    """Result of :func:`round_cost_matrix`.

    ``ok`` is ``True`` exactly when a feasible optimal rounding was found.
    When ``ok`` is ``False``, ``conflicts`` holds the mutually conflicting
    marginal limits and ``reason`` explains the contradiction.
    """

    ok: bool
    row_keys: tuple[Any, ...] = ()
    col_keys: tuple[Any, ...] = ()
    matrix: tuple[tuple[int, ...], ...] | None = None
    row_totals: dict[Any, int] = field(default_factory=dict)
    col_totals: dict[Any, int] = field(default_factory=dict)
    exact_row_totals: dict[Any, Fraction] = field(default_factory=dict)
    exact_col_totals: dict[Any, Fraction] = field(default_factory=dict)
    total_abs_error: Fraction | None = None
    scaled_primary_cost: int | None = None
    scale: int | None = None
    tie_break_order: tuple[tuple[Any, Any], ...] = ()
    conflicts: list[ConflictItem] = field(default_factory=list)
    reason: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def values(self) -> dict[tuple[Any, Any], int]:
        """The rounded relation as ``{(row_pk, col_pk): amount_cents}``."""
        if self.matrix is None:
            return {}
        return {
            (r, c): self.matrix[i][j]
            for i, r in enumerate(self.row_keys)
            for j, c in enumerate(self.col_keys)
        }

    def to_records(
        self,
        row_field: str = "department",
        col_field: str = "resource_pool",
        amount_field: str = "amount_cents",
    ) -> list[dict[str, Any]]:
        """Return the new relation as a list of row-oriented records."""
        if not self.ok or self.matrix is None:
            return []
        records: list[dict[str, Any]] = []
        for i, r in enumerate(self.row_keys):
            for j, c in enumerate(self.col_keys):
                records.append(
                    {row_field: r, col_field: c, amount_field: self.matrix[i][j]}
                )
        return records

    def to_jsonable(self) -> dict[str, Any]:
        """JSON-friendly view (``Fraction`` values rendered as strings)."""
        return {
            "ok": self.ok,
            "row_keys": list(self.row_keys),
            "col_keys": list(self.col_keys),
            "matrix": [list(row) for row in (self.matrix or ())],
            "row_totals": {str(k): v for k, v in self.row_totals.items()},
            "col_totals": {str(k): v for k, v in self.col_totals.items()},
            "exact_row_totals": {
                str(k): str(v) for k, v in self.exact_row_totals.items()
            },
            "exact_col_totals": {
                str(k): str(v) for k, v in self.exact_col_totals.items()
            },
            "total_abs_error": (
                str(self.total_abs_error) if self.total_abs_error is not None else None
            ),
            "scaled_primary_cost": self.scaled_primary_cost,
            "tie_break_order": [list(cell) for cell in self.tie_break_order],
            "conflicts": [c.to_dict() for c in self.conflicts],
            "reason": self.reason,
            "diagnostics": self.diagnostics,
        }


# ---------------------------------------------------------------------------
# Residual flow machinery (Dinic max flow + lower-bound circulation)
# ---------------------------------------------------------------------------


@dataclass
class EdgeSpec:
    eid: str
    u: int
    v: int
    lo: int
    hi: int
    cost: int = 0


class _DEdge:
    __slots__ = ("to", "rev", "cap", "init_cap")

    def __init__(self, to: int, rev: int, cap: int):
        self.to = to
        self.rev = rev
        self.cap = cap
        self.init_cap = cap


class Dinic:
    def __init__(self, n: int):
        self.n = n
        self.g: list[list[_DEdge]] = [[] for _ in range(n)]

    def add_edge(self, u: int, v: int, cap: int) -> _DEdge:
        forward = _DEdge(v, len(self.g[v]), cap)
        backward = _DEdge(u, len(self.g[u]), 0)
        forward.rev = len(self.g[v])
        backward.rev = len(self.g[u])
        self.g[u].append(forward)
        self.g[v].append(backward)
        return forward

    def max_flow(self, s: int, t: int) -> int:
        total = 0
        big = 10**30
        while True:
            level = [-1] * self.n
            level[s] = 0
            queue = [s]
            head = 0
            while head < len(queue):
                u = queue[head]
                head += 1
                for e in self.g[u]:
                    if e.cap > 0 and level[e.to] < 0:
                        level[e.to] = level[u] + 1
                        queue.append(e.to)
            if level[t] < 0:
                return total
            it = [0] * self.n

            def dfs(u: int, pushed: int) -> int:
                if u == t:
                    return pushed
                while it[u] < len(self.g[u]):
                    e = self.g[u][it[u]]
                    if e.cap > 0 and level[e.to] == level[u] + 1:
                        sent = dfs(e.to, min(pushed, e.cap))
                        if sent:
                            e.cap -= sent
                            self.g[e.to][e.rev].cap += sent
                            return sent
                    it[u] += 1
                return 0

            while True:
                pushed = dfs(s, big)
                if not pushed:
                    break
                total += pushed

    def reachable(self, s: int) -> set[int]:
        seen = {s}
        queue = [s]
        head = 0
        while head < len(queue):
            u = queue[head]
            head += 1
            for e in self.g[u]:
                if e.cap > 0 and e.to not in seen:
                    seen.add(e.to)
                    queue.append(e.to)
        return seen


def lower_bound_circulation(
    edges: Sequence[EdgeSpec], n_nodes: int
) -> tuple[bool, dict[str, int], dict[str, Any]]:
    """Find a feasible circulation satisfying ``lo <= f <= hi``.

    Uses the standard super-source/super-sink transformation.  Returns
    ``(ok, flows_by_eid, info)`` where ``flows[eid]`` is the reconstructed
    flow on each original edge.
    """
    ss = n_nodes
    tt = n_nodes + 1
    dinic = Dinic(n_nodes + 2)
    demand = [0] * n_nodes
    reduced_refs: dict[str, tuple[_DEdge, int]] = {}

    for e in edges:
        if e.hi < e.lo:
            raise ValueError(f"edge {e.eid} has lower bound above upper bound")
        reduced = dinic.add_edge(e.u, e.v, e.hi - e.lo)
        reduced_refs[e.eid] = (reduced, e.lo)
        demand[e.v] += e.lo  # lower flow enters v
        demand[e.u] -= e.lo  # lower flow leaves u

    required = 0
    for v, d in enumerate(demand):
        if d > 0:
            dinic.add_edge(ss, v, d)
            required += d
        elif d < 0:
            dinic.add_edge(v, tt, -d)

    sent = dinic.max_flow(ss, tt)
    ok = sent == required

    flows: dict[str, int] = {}
    for eid, (reduced, lo) in reduced_refs.items():
        extra = reduced.init_cap - reduced.cap
        flows[eid] = lo + extra

    reachable = dinic.reachable(ss) if not ok else set()
    return ok, flows, {
        "required": required,
        "sent": sent,
        "reachable": reachable,
        "dinic": dinic,
        "ss": ss,
        "tt": tt,
    }


# ---------------------------------------------------------------------------
# Min-cost circulation via residual negative-cycle cancellation
# ---------------------------------------------------------------------------

_Arc = tuple  # (to, cap, cost, eid, sign)


def _extract_parent_cycle(
    start: int,
    parent_node: list[int],
    parent_arc: list[_Arc | None],
    n_nodes: int,
) -> tuple[list[_Arc], int] | None:
    """Follow parent pointers from ``start`` onto the parent-graph cycle and
    return its residual arcs together with the bottleneck capacity."""
    x = start
    for _ in range(n_nodes):
        p = parent_node[x]
        if p == -1:
            return None
        x = p
    cycle_arcs: list[_Arc] = []
    cur = x
    guard = 0
    while True:
        arc = parent_arc[cur]
        p = parent_node[cur]
        if arc is None or p == -1:
            return None
        cycle_arcs.append(arc)
        cur = p
        guard += 1
        if cur == x:
            break
        if guard > n_nodes + 2:
            return None
    delta = min(arc[1] for arc in cycle_arcs)
    if delta <= 0:
        return None
    return cycle_arcs, delta


def _find_negative_cycle_bf(
    graph: list[list[_Arc]], n_nodes: int
) -> tuple[list[_Arc], int] | None:
    """Bellman-Ford negative-cycle detection with parent-chain extraction.

    Distances start at 0 for every node, equivalent to an implicit
    super-source with zero-cost edges to all nodes, so any negative cycle
    anywhere is found.
    """
    dist = [0] * n_nodes
    parent_node = [-1] * n_nodes
    parent_arc: list[_Arc | None] = [None] * n_nodes
    last_changed = -1

    for _ in range(n_nodes):
        changed = -1
        for u in range(n_nodes):
            du = dist[u]
            for arc in graph[u]:
                to, cap, cost, _eid, _sign = arc
                if cap <= 0:
                    continue
                nd = du + cost
                if nd < dist[to]:
                    dist[to] = nd
                    parent_node[to] = u
                    parent_arc[to] = arc
                    changed = to
        if changed == -1:
            return None
        last_changed = changed

    return _extract_parent_cycle(last_changed, parent_node, parent_arc, n_nodes)


def _find_negative_cycle_spfa(
    graph: list[list[_Arc]], n_nodes: int
) -> tuple[list[_Arc], int] | None:
    """Queue-based SPFA cycle search (fast on this layered flow graph).

    All nodes start queued with distance 0, modelling a zero-cost
    super-source edge to every node.  A parent-chain length reaching
    ``n_nodes`` signals a cycle; the extracted cycle is cost-verified.
    """
    dist = [0] * n_nodes
    parent_node = [-1] * n_nodes
    parent_arc: list[_Arc | None] = [None] * n_nodes
    path_len = [0] * n_nodes
    in_queue = [True] * n_nodes
    queue: deque[int] = deque(range(n_nodes))

    while queue:
        u = queue.popleft()
        in_queue[u] = False
        du = dist[u]
        for arc in graph[u]:
            to, cap, cost, _eid, _sign = arc
            if cap <= 0:
                continue
            nd = du + cost
            if nd < dist[to]:
                dist[to] = nd
                parent_node[to] = u
                parent_arc[to] = arc
                path_len[to] = path_len[u] + 1
                if path_len[to] >= n_nodes:
                    found = _extract_parent_cycle(
                        to, parent_node, parent_arc, n_nodes
                    )
                    if found is not None:
                        cycle_arcs, delta = found
                        if sum(a[2] for a in cycle_arcs) < 0:
                            return cycle_arcs, delta
                    # Extraction/cost anomaly: let Bellman-Ford decide.
                    return _find_negative_cycle_bf(graph, n_nodes)
                if not in_queue[to]:
                    in_queue[to] = True
                    queue.append(to)
    return None


def _find_negative_cycle(
    graph: list[list[_Arc]], n_nodes: int
) -> tuple[list[_Arc], int] | None:
    return _find_negative_cycle_spfa(graph, n_nodes)


def minimize_circulation_cost(
    edges: Sequence[EdgeSpec], flows: dict[str, int]
) -> tuple[dict[str, int], int]:
    """Cancel negative residual cycles until the circulation is optimal."""
    iterations = 0
    max_iterations = 1_000_000

    while True:
        graph: list[list[_Arc]] = [[] for _ in range(max((e.v for e in edges), default=0) + 1)]
        n_nodes = len(graph)
        for e in edges:
            f = flows[e.eid]
            if f < e.hi:
                graph[e.u].append((e.v, e.hi - f, e.cost, e.eid, +1))
            if f > e.lo:
                graph[e.v].append((e.u, f - e.lo, -e.cost, e.eid, -1))
        # Ensure all node indices exist (graph sized by max v; u <= max v).
        cycle = _find_negative_cycle(graph, n_nodes)
        if cycle is None:
            return flows, iterations
        cycle_arcs, delta = cycle
        for arc in cycle_arcs:
            _to, _cap, _cost, eid, sign = arc
            flows[eid] += sign * delta
        iterations += 1
        if iterations > max_iterations:
            raise RuntimeError("cycle cancellation failed to converge")


# ---------------------------------------------------------------------------
# Model construction and diagnosis
# ---------------------------------------------------------------------------


@dataclass
class _Constraint:
    cid: str
    kind: str
    message: str
    limits: dict[str, Any]
    row_key: Any = None
    col_key: Any = None

    def item(self) -> ConflictItem:
        return ConflictItem(
            cid=self.cid,
            kind=self.kind,
            message=self.message,
            limits=dict(self.limits),
            row_key=self.row_key,
            col_key=self.col_key,
        )


class _Model:
    """All exact facts and the network encoding for one rounding request."""

    def __init__(
        self,
        row_keys: tuple[Any, ...],
        col_keys: tuple[Any, ...],
        a: list[list[Fraction]],
        locked: dict[tuple[Any, Any], int],
        fixed_rows: dict[Any, int],
        fixed_cols: dict[Any, int],
    ):
        self.R = row_keys
        self.C = col_keys
        self.nR = len(row_keys)
        self.nC = len(col_keys)
        self.A = a
        self.lock_map = locked
        self.fixed_rows = fixed_rows
        self.fixed_cols = fixed_cols

        self.idx_r = {r: i for i, r in enumerate(row_keys)}
        self.idx_c = {c: j for j, c in enumerate(col_keys)}

        self.lo: list[list[int]] = []
        self.hi: list[list[int]] = []
        self.integer_cell: list[list[bool]] = []
        self.frac: list[list[Fraction]] = []
        self.d_frac: list[list[Fraction | None]] = []

        denominators: set[int] = set()
        for i in range(self.nR):
            lo_row: list[int] = []
            hi_row: list[int] = []
            int_row: list[bool] = []
            f_row: list[Fraction] = []
            d_row: list[Fraction | None] = []
            for j in range(self.nC):
                av = a[i][j]
                lo = av.numerator // av.denominator  # exact floor, also for negatives
                if av.denominator == 1:
                    hi = lo
                    is_int = True
                    f = Fraction(0)
                    d = None
                else:
                    hi = lo + 1
                    is_int = False
                    f = av - lo
                    d = Fraction(1) - 2 * f
                    denominators.add(d.denominator)
                lo_row.append(lo)
                hi_row.append(hi)
                int_row.append(is_int)
                f_row.append(f)
                d_row.append(d)
            self.lo.append(lo_row)
            self.hi.append(hi_row)
            self.integer_cell.append(int_row)
            self.frac.append(f_row)
            self.d_frac.append(d_row)

        self.scale = 1
        for den in denominators:
            self.scale = math.lcm(self.scale, den)

        # Scaled primary coefficients D = SCALE * (1 - 2f).
        self.D: list[list[int]] = [
            [
                0 if self.integer_cell[i][j]
                else (self.scale * self.d_frac[i][j]).numerator  # type: ignore[operator]
                for j in range(self.nC)
            ]
            for i in range(self.nR)
        ]

        # Row / column aggregate margins.
        self.L_row = [sum(self.lo[i]) for i in range(self.nR)]
        self.L_col = [sum(self.lo[i][j] for i in range(self.nR)) for j in range(self.nC)]
        self.m_row = [sum(0 if self.integer_cell[i][j] else 1 for j in range(self.nC))
                      for i in range(self.nR)]
        self.m_col = [sum(0 if self.integer_cell[i][j] else 1 for i in range(self.nR))
                      for j in range(self.nC)]
        self.exact_row_totals = [sum(a[i]) for i in range(self.nR)]
        self.exact_col_totals = [sum(a[i][j] for i in range(self.nR)) for j in range(self.nC)]

        self.row_bounds: list[tuple[int, int]] = []
        self.col_bounds: list[tuple[int, int]] = []
        for i in range(self.nR):
            rt = self.exact_row_totals[i]
            qlo = rt.numerator // rt.denominator
            qhi = qlo if rt.denominator == 1 else qlo + 1
            if self.R[i] in fixed_rows:
                rb = fixed_rows[self.R[i]] - self.L_row[i]
                self.row_bounds.append((rb, rb))
            else:
                self.row_bounds.append((qlo - self.L_row[i], qhi - self.L_row[i]))
        for j in range(self.nC):
            ct = self.exact_col_totals[j]
            qlo = ct.numerator // ct.denominator
            qhi = qlo if ct.denominator == 1 else qlo + 1
            if self.C[j] in fixed_cols:
                cb = fixed_cols[self.C[j]] - self.L_col[j]
                self.col_bounds.append((cb, cb))
            else:
                self.col_bounds.append((qlo - self.L_col[j], qhi - self.L_col[j]))

        # Hierarchical tie-break weights over free (unlocked, non-integer)
        # cells scanned in primary-key order.
        free_cells: list[tuple[int, int]] = []
        for i in range(self.nR):
            for j in range(self.nC):
                if self.integer_cell[i][j]:
                    continue
                if (self.R[i], self.C[j]) in locked:
                    continue
                free_cells.append((i, j))
        self.free_cells = free_cells
        n_free = len(free_cells)
        self.big = 1 << n_free
        self.tie_weight: dict[tuple[int, int], int] = {}
        for rank, (i, j) in enumerate(free_cells):
            self.tie_weight[(i, j)] = 1 << (n_free - 1 - rank)
        self.hier_cost: list[list[int]] = [
            [0 if self.integer_cell[i][j]
             else self.big * self.D[i][j] + self.tie_weight.get((i, j), 0)
             for j in range(self.nC)]
            for i in range(self.nR)
        ]

        # Node layout: S=0, rows, cols, T.
        self.S = 0
        self.R0 = 1
        self.C0 = 1 + self.nR
        self.T = 1 + self.nR + self.nC
        self.n_nodes = self.T + 1
        self.inf = self.nR * self.nC + 1

        self.node_names = ["source"]
        self.node_names += [f"row:{r!r}" for r in self.R]
        self.node_names += [f"col:{c!r}" for c in self.C]
        self.node_names += ["sink"]

        # Named caller constraints (the candidates for the conflict core).
        self.constraints: dict[str, _Constraint] = {}
        self.cid_order: list[str] = []
        self.lock_cid: dict[tuple[int, int], str] = {}
        self.lock_z: dict[tuple[int, int], int] = {}
        self._build_constraint_descriptors()

    # -- constraint descriptors -------------------------------------------

    def _add(self, c: _Constraint) -> None:
        self.constraints[c.cid] = c
        self.cid_order.append(c.cid)

    def _build_constraint_descriptors(self) -> None:
        for i, r in enumerate(self.R):
            cid = f"row:{r}"
            if r in self.fixed_rows:
                target = self.fixed_rows[r]
                rb = self.row_bounds[i][0]
                self._add(_Constraint(
                    cid=cid,
                    kind="fixed_row_total",
                    message=(
                        f"部门 {r!r} 的已定合计为 {target} 整分；"
                        f"各格取相邻整分后该行的舍入二进制余量必须为 {rb}。"
                    ),
                    limits={
                        "row_key": r,
                        "required_total_cents": target,
                        "exact_row_total": str(self.exact_row_totals[i]),
                        "reachable_total_range_cents": [
                            self.L_row[i], self.L_row[i] + self.m_row[i]
                        ],
                        "required_binary_sum": rb,
                    },
                    row_key=r,
                ))
            else:
                rt = self.exact_row_totals[i]
                qlo = rt.numerator // rt.denominator
                qhi = qlo if rt.denominator == 1 else qlo + 1
                lo_b, hi_b = self.row_bounds[i]
                self._add(_Constraint(
                    cid=cid,
                    kind="adjacent_row_total",
                    message=(
                        f"部门 {r!r} 的合计只能取精确合计 {rt} 的相邻整分 "
                        f"[{qlo}, {qhi}]（舍入余量 ∈ [{lo_b}, {hi_b}]）。"
                    ),
                    limits={
                        "row_key": r,
                        "exact_row_total": str(rt),
                        "adjacent_total_cents": [qlo, qhi],
                        "allowed_binary_sum": [lo_b, hi_b],
                    },
                    row_key=r,
                ))
        for j, c in enumerate(self.C):
            cid = f"col:{c}"
            if c in self.fixed_cols:
                target = self.fixed_cols[c]
                cb = self.col_bounds[j][0]
                self._add(_Constraint(
                    cid=cid,
                    kind="fixed_col_total",
                    message=(
                        f"资源池 {c!r} 的已定合计为 {target} 整分；"
                        f"各格取相邻整分后该列的舍入二进制余量必须为 {cb}。"
                    ),
                    limits={
                        "col_key": c,
                        "required_total_cents": target,
                        "exact_col_total": str(self.exact_col_totals[j]),
                        "reachable_total_range_cents": [
                            self.L_col[j], self.L_col[j] + self.m_col[j]
                        ],
                        "required_binary_sum": cb,
                    },
                    col_key=c,
                ))
            else:
                ct = self.exact_col_totals[j]
                qlo = ct.numerator // ct.denominator
                qhi = qlo if ct.denominator == 1 else qlo + 1
                lo_b, hi_b = self.col_bounds[j]
                self._add(_Constraint(
                    cid=cid,
                    kind="adjacent_col_total",
                    message=(
                        f"资源池 {c!r} 的合计只能取精确合计 {ct} 的相邻整分 "
                        f"[{qlo}, {qhi}]（舍入余量 ∈ [{lo_b}, {hi_b}]）。"
                    ),
                    limits={
                        "col_key": c,
                        "exact_col_total": str(ct),
                        "adjacent_total_cents": [qlo, qhi],
                        "allowed_binary_sum": [lo_b, hi_b],
                    },
                    col_key=c,
                ))
        # Locks in primary-key cell order.
        for i in range(self.nR):
            for j in range(self.nC):
                key = (self.R[i], self.C[j])
                if key not in self.lock_map:
                    continue
                lv = self.lock_map[key]
                if self.integer_cell[i][j]:
                    z = lv - self.lo[i][j]  # only valid when lv == lo
                else:
                    z = lv - self.lo[i][j]
                cid = f"lock:({self.R[i]!r},{self.C[j]!r})"
                self.lock_cid[(i, j)] = cid
                self.lock_z[(i, j)] = z
                adjacent = [self.lo[i][j]] if self.integer_cell[i][j] else [
                    self.lo[i][j], self.hi[i][j]
                ]
                self._add(_Constraint(
                    cid=cid,
                    kind="locked_cell",
                    message=(
                        f"锁定格 部门 {self.R[i]!r} / 资源池 {self.C[j]!r} "
                        f"固定为 {lv} 整分；该格精确值 {self.A[i][j]} 的相邻整分为 "
                        f"{adjacent}。"
                    ),
                    limits={
                        "row_key": self.R[i],
                        "col_key": self.C[j],
                        "exact_cell_value": str(self.A[i][j]),
                        "adjacent_cell_cents": adjacent,
                        "locked_value_cents": lv,
                        "binary_choice": z,
                    },
                    row_key=self.R[i],
                    col_key=self.C[j],
                ))

    # -- network construction ---------------------------------------------

    def rn(self, i: int) -> int:
        return self.R0 + i

    def cn(self, j: int) -> int:
        return self.C0 + j

    def build_edges(self, active: set[str] | None) -> list[EdgeSpec]:
        """Build the circulation network.

        Constraints whose cid is not in ``active`` are relaxed to the
        physical range imposed only by cell adjacency (used by MUS).
        """
        if active is None:
            active = set(self.cid_order)
        edges: list[EdgeSpec] = []

        for i, r in enumerate(self.R):
            cid = f"row:{r}"
            if cid in active:
                lo_b, hi_b = self.row_bounds[i]
            else:
                lo_b, hi_b = 0, self.m_row[i]
            edges.append(EdgeSpec(f"SR:{i}", self.S, self.rn(i), lo_b, hi_b, 0))

        for i in range(self.nR):
            for j in range(self.nC):
                if self.integer_cell[i][j]:
                    continue  # value is exactly integral; no binary decision
                cid = self.lock_cid.get((i, j))
                if cid is not None:
                    if cid in active:
                        z = self.lock_z[(i, j)]
                        lo_b = hi_b = z
                    else:
                        lo_b, hi_b = 0, 1
                else:
                    lo_b, hi_b = 0, 1
                edges.append(EdgeSpec(
                    f"RC:{i}:{j}", self.rn(i), self.cn(j),
                    lo_b, hi_b, self.hier_cost[i][j],
                ))

        for j, c in enumerate(self.C):
            cid = f"col:{c}"
            if cid in active:
                lo_b, hi_b = self.col_bounds[j]
            else:
                lo_b, hi_b = 0, self.m_col[j]
            edges.append(EdgeSpec(f"CT:{j}", self.cn(j), self.T, lo_b, hi_b, 0))

        edges.append(EdgeSpec("TS", self.T, self.S, 0, self.inf, 0))
        return edges

    def is_feasible(self, active: set[str] | None) -> bool:
        edges = self.build_edges(active)
        ok, _flows, _info = lower_bound_circulation(edges, self.n_nodes)
        return ok

    # -- local (cheap) consistency checks ---------------------------------

    def local_conflicts(self) -> list[ConflictItem]:
        """Direct contradictions between one caller limit and the adjacent
        cell margins.  Each contradiction is returned as a pair of named
        marginal limits (the caller constraint and the opposing envelope)."""
        items: list[ConflictItem] = []
        # Lock value must be one of the adjacent integers of its exact cell.
        for (r, c), lv in self.lock_map.items():
            i = self.idx_r[r]
            j = self.idx_c[c]
            adjacent = [self.lo[i][j]] if self.integer_cell[i][j] else [
                self.lo[i][j], self.hi[i][j]
            ]
            if lv not in adjacent:
                items.append(ConflictItem(
                    cid=f"lock-range:({r!r},{c!r})",
                    kind="locked_cell",
                    message=(
                        f"锁定格 {r!r}/{c!r} 被固定为 {lv}，该锁定边际要求 "
                        f"x({r!r},{c!r}) = {lv}。"
                    ),
                    limits={
                        "row_key": r,
                        "col_key": c,
                        "locked_value_cents": lv,
                    },
                    row_key=r,
                    col_key=c,
                ))
                items.append(ConflictItem(
                    cid=f"cell-margin:({r!r},{c!r})",
                    kind="cell_adjacent_margin",
                    message=(
                        f"单元格 {r!r}/{c!r} 的精确值为 {self.A[i][j]}，"
                        f"每格必须取精确值相邻的整分 {adjacent}；"
                        f"锁定值 {lv} 不在该边际区间内。"
                    ),
                    limits={
                        "row_key": r,
                        "col_key": c,
                        "exact_cell_value": str(self.A[i][j]),
                        "adjacent_cell_cents": adjacent,
                    },
                    row_key=r,
                    col_key=c,
                ))
        # A finalized total must lie in the broad range reachable from the
        # per-cell adjacent choices (locks can only shrink this further).
        for i, r in enumerate(self.R):
            if r not in self.fixed_rows:
                continue
            target = self.fixed_rows[r]
            low_total = self.L_row[i]
            high_total = self.L_row[i] + self.m_row[i]
            if not (low_total <= target <= high_total):
                items.append(ConflictItem(
                    cid=f"row-total-range:{r!r}",
                    kind="fixed_row_total",
                    message=f"部门 {r!r} 的已定合计边际要求行合计 = {target} 整分。",
                    limits={
                        "row_key": r,
                        "required_total_cents": target,
                    },
                    row_key=r,
                ))
                items.append(ConflictItem(
                    cid=f"row-cell-envelope:{r!r}",
                    kind="row_cell_margin_envelope",
                    message=(
                        f"部门 {r!r} 的 {self.m_row[i]} 个非整数格各自只能取相邻整分，"
                        f"行合计的可达边际区间为 [{low_total}, {high_total}]；"
                        f"已定合计 {target} 落在区间之外。"
                    ),
                    limits={
                        "row_key": r,
                        "exact_row_total": str(self.exact_row_totals[i]),
                        "reachable_total_range_cents": [low_total, high_total],
                        "variable_cell_count": self.m_row[i],
                    },
                    row_key=r,
                ))
        for j, c in enumerate(self.C):
            if c not in self.fixed_cols:
                continue
            target = self.fixed_cols[c]
            low_total = self.L_col[j]
            high_total = self.L_col[j] + self.m_col[j]
            if not (low_total <= target <= high_total):
                items.append(ConflictItem(
                    cid=f"col-total-range:{c!r}",
                    kind="fixed_col_total",
                    message=f"资源池 {c!r} 的已定合计边际要求列合计 = {target} 整分。",
                    limits={
                        "col_key": c,
                        "required_total_cents": target,
                    },
                    col_key=c,
                ))
                items.append(ConflictItem(
                    cid=f"col-cell-envelope:{c!r}",
                    kind="col_cell_margin_envelope",
                    message=(
                        f"资源池 {c!r} 的 {self.m_col[j]} 个非整数格各自只能取相邻整分，"
                        f"列合计的可达边际区间为 [{low_total}, {high_total}]；"
                        f"已定合计 {target} 落在区间之外。"
                    ),
                    limits={
                        "col_key": c,
                        "exact_col_total": str(self.exact_col_totals[j]),
                        "reachable_total_range_cents": [low_total, high_total],
                        "variable_cell_count": self.m_col[j],
                    },
                    col_key=c,
                ))
        return items

    def minimal_conflict_core(self) -> tuple[list[_Constraint], dict[str, Any]]:
        """Deletion-based minimal unsat core over named caller constraints."""
        all_cids = list(self.cid_order)
        core: set[str] = set(all_cids)
        removed: list[str] = []
        for cid in all_cids:
            trial = core - {cid}
            if not self.is_feasible(trial):
                core.discard(cid)
                removed.append(cid)
        core_cids = [cid for cid in all_cids if cid in core]
        core_constraints = [self.constraints[cid] for cid in core_cids]

        # Re-run the core itself to collect cut evidence for reconciliation.
        edges = self.build_edges(set(core_cids))
        ok, _flows, info = lower_bound_circulation(edges, self.n_nodes)
        cut_edges: list[dict[str, Any]] = []
        reach = info["reachable"]
        if not ok:
            for e in edges:
                if e.u in reach and e.v not in reach:
                    cut_edges.append({
                        "edge": e.eid,
                        "from": self.node_names[e.u],
                        "to": self.node_names[e.v],
                        "lower": e.lo,
                        "upper": e.hi,
                    })
        diag = {
            "method": "deletion_minimal_unsat_core",
            "core_cids": core_cids,
            "redundant_constraints_removed": removed,
            "core_feasible": ok,
            "flow_required": info["required"],
            "flow_sent": info["sent"],
            "residual_cut_crossing_edges": cut_edges,
        }
        return core_constraints, diag


# ---------------------------------------------------------------------------
# Input normalization
# ---------------------------------------------------------------------------


def _normalize_inputs(
    matrix: Any,
    row_keys: Sequence[Any] | None,
    col_keys: Sequence[Any] | None,
    row_order: Sequence[Any] | None,
    col_order: Sequence[Any] | None,
    fixed_row_totals: Mapping[Any, Any] | None,
    fixed_col_totals: Mapping[Any, Any] | None,
    locked: Mapping[Any, Any] | None,
) -> tuple[_Model, tuple[Any, ...], tuple[Any, ...], dict[Any, int],
          dict[Any, int], dict[tuple[Any, Any], int]]:
    # ---- matrix + key universe ------------------------------------------
    matrix_map: dict[Any, Mapping[Any, Any]]
    if isinstance(matrix, Mapping):
        matrix_map = {k: v for k, v in matrix.items()}
        r_universe = list(row_keys) if row_keys is not None else list(matrix_map.keys())
        for r in r_universe:
            if r not in matrix_map:
                raise ValueError(f"row key {r!r} not present in matrix")
        if col_keys is not None:
            c_universe = list(col_keys)
        else:
            c_set: set[Any] = set()
            for row in matrix_map.values():
                if not isinstance(row, Mapping):
                    raise TypeError("mapping matrix rows must be mappings")
                c_set.update(row.keys())
            c_universe = list(c_set)
    elif isinstance(matrix, Sequence) and not isinstance(matrix, (str, bytes)):
        if row_keys is None or col_keys is None:
            raise ValueError(
                "list-of-lists matrix requires explicit row_keys and col_keys"
            )
        r_universe = list(row_keys)
        c_universe = list(col_keys)
        rows = list(matrix)
        if len(rows) != len(r_universe):
            raise ValueError("number of matrix rows does not match row_keys")
        matrix_map = {}
        for r, row in zip(r_universe, rows):
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
                raise TypeError("each matrix row must be a sequence")
            if len(row) != len(c_universe):
                raise ValueError(f"row {r!r} length does not match col_keys")
            matrix_map[r] = {c: v for c, v in zip(c_universe, row)}
    else:
        raise TypeError(
            "matrix must be a {row_key: {col_key: value}} mapping or a list of lists"
        )

    if len(set(r_universe)) != len(r_universe):
        raise ValueError("duplicate row keys")
    if len(set(c_universe)) != len(c_universe):
        raise ValueError("duplicate column keys")

    R = tuple(row_order) if row_order is not None else _sorted_keys(r_universe)
    C = tuple(col_order) if col_order is not None else _sorted_keys(c_universe)
    if len(set(R)) != len(R):
        raise ValueError("duplicate keys in row_order")
    if len(set(C)) != len(C):
        raise ValueError("duplicate keys in col_order")
    missing_r = [r for r in R if r not in matrix_map]
    missing_c = [c for c in C if c not in c_universe]
    if missing_r:
        raise ValueError(f"row_order contains unknown row keys: {missing_r}")
    if missing_c:
        raise ValueError(f"col_order contains unknown column keys: {missing_c}")

    # ---- exact values ----------------------------------------------------
    a: list[list[Fraction]] = []
    for r in R:
        row_map = matrix_map[r]
        a.append([to_fraction(row_map[c]) for c in C])

    # ---- fixed totals ----------------------------------------------------
    fixed_rows: dict[Any, int] = {}
    if fixed_row_totals is not None:
        for r, v in fixed_row_totals.items():
            if r not in {*R}:
                raise ValueError(f"fixed_row_totals references unknown row {r!r}")
            fixed_rows[r] = _as_whole_cents(v, f"fixed_row_total[{r!r}]")
    fixed_cols: dict[Any, int] = {}
    if fixed_col_totals is not None:
        for c, v in fixed_col_totals.items():
            if c not in {*C}:
                raise ValueError(f"fixed_col_totals references unknown col {c!r}")
            fixed_cols[c] = _as_whole_cents(v, f"fixed_col_total[{c!r}]")

    # ---- locks (flat (r,c)->v or nested r->{c:v}) -----------------------
    lock_map: dict[tuple[Any, Any], int] = {}
    if locked is not None:
        for key, val in locked.items():
            if isinstance(key, tuple) and len(key) == 2:
                r, c = key
                lock_map[(r, c)] = _as_whole_cents(val, "locked value")
            elif isinstance(val, Mapping):
                r = key
                for c, lv in val.items():
                    lock_map[(r, c)] = _as_whole_cents(lv, f"locked value[{r!r},{c!r}]")
            else:
                raise ValueError(
                    "locked must be {(row, col): cents} or {row: {col: cents}}"
                )
    for (r, c) in lock_map:
        if r not in {*R}:
            raise ValueError(f"locked cell references unknown row {r!r}")
        if c not in {*C}:
            raise ValueError(f"locked cell references unknown col {c!r}")

    model = _Model(R, C, a, lock_map, fixed_rows, fixed_cols)
    return model, R, C, fixed_rows, fixed_cols, lock_map


# ---------------------------------------------------------------------------
# Public operator
# ---------------------------------------------------------------------------


def round_cost_matrix(
    matrix: Mapping[Any, Mapping[Any, Any]] | Sequence[Sequence[Any]],
    row_keys: Sequence[Any] | None = None,
    col_keys: Sequence[Any] | None = None,
    *,
    fixed_row_totals: Mapping[Any, Any] | None = None,
    fixed_col_totals: Mapping[Any, Any] | None = None,
    locked: Mapping[Any, Any] | None = None,
    row_order: Sequence[Any] | None = None,
    col_order: Sequence[Any] | None = None,
) -> RoundingResult:
    """Round the cost matrix to whole cents under the stated margin rules.

    Parameters
    ----------
    matrix:
        Either ``{row_key: {col_key: value}}`` or a list of rows (then
        ``row_keys``/``col_keys`` are required).  Values may be ``int``,
        ``str`` (decimal or fraction), ``Decimal`` or ``Fraction``; all
        decisions use exact arithmetic.
    row_keys, col_keys:
        Key labels for a list-of-lists matrix, or an explicit key universe
        for a mapping matrix.
    fixed_row_totals / fixed_col_totals:
        Optional mappings ``key -> finalized whole-cent total``.
    locked:
        Either ``{(row_key, col_key): cents}`` or nested
        ``{row_key: {col_key: cents}}``.  The locked cent value must be one
        of the cell's adjacent integers.
    row_order / col_order:
        Optional explicit primary-key order.  Defaults to ascending key
        order (homogeneous natural ordering).  This order defines both the
        output relation order and the lexicographic tie-break scan.

    Returns
    -------
    RoundingResult
        ``ok=True`` with the unique optimal relation; otherwise ``ok=False``
        with a minimal set of conflicting marginal limits in ``conflicts``.
    """
    model, R, C, _fr, _fc, _locks = _normalize_inputs(
        matrix, row_keys, col_keys, row_order, col_order,
        fixed_row_totals, fixed_col_totals, locked,
    )

    # ---- direct local contradictions (lock vs cell margins, etc.) -------
    local = model.local_conflicts()
    if local:
        return RoundingResult(
            ok=False,
            row_keys=R,
            col_keys=C,
            conflicts=local,
            reason="存在与单元格相邻整分边际直接矛盾的锁定或已定合计，无法构造舍入关系。",
            diagnostics={"method": "local_consistency_check", "conflict_count": len(local)},
        )

    # ---- full feasibility with all caller constraints -------------------
    edges = model.build_edges(active=set(model.cid_order))
    ok, flows, info = lower_bound_circulation(edges, model.n_nodes)

    if not ok:
        core, diag = model.minimal_conflict_core()
        conflicts = [c.item() for c in core]
        kinds = ", ".join(sorted({c.kind for c in conflicts}))
        reason = (
            "约束集合不可行：以下相互冲突的边际限制无法同时满足，"
            f"请对账后调整（冲突类型：{kinds}）。"
        )
        diag["full_feasibility"] = {
            "required_flow": info["required"],
            "sent_flow": info["sent"],
        }
        return RoundingResult(
            ok=False,
            row_keys=R,
            col_keys=C,
            conflicts=conflicts,
            reason=reason,
            diagnostics=diag,
        )

    # ---- global optimisation: primary error then PK lex tie-break -------
    flows, cycles = minimize_circulation_cost(edges, flows)

    matrix_out: list[tuple[int, ...]] = []
    chosen_b: dict[tuple[int, int], int] = {}
    for i in range(model.nR):
        row_out: list[int] = []
        for j in range(model.nC):
            if model.integer_cell[i][j]:
                value = model.lo[i][j]
            else:
                eid = f"RC:{i}:{j}"
                b = int(flows[eid])
                if b not in (0, 1):
                    raise RuntimeError(f"non-binary rounding decision at ({i},{j}): {b}")
                chosen_b[(i, j)] = b
                value = model.lo[i][j] + b
            row_out.append(value)
        matrix_out.append(tuple(row_out))

    row_totals = {R[i]: sum(matrix_out[i]) for i in range(model.nR)}
    col_totals = {
        C[j]: sum(matrix_out[i][j] for i in range(model.nR))
        for j in range(model.nC)
    }
    total_error = sum(
        abs(Fraction(matrix_out[i][j]) - model.A[i][j])
        for i in range(model.nR)
        for j in range(model.nC)
    )
    scaled_primary = sum(
        model.D[i][j] * chosen_b[(i, j)]
        for (i, j) in chosen_b
    )
    tie_order = tuple((R[i], C[j]) for (i, j) in model.free_cells)

    # Final invariant checks (defensive; the network guarantees these).
    for i, r in enumerate(R):
        lo_b, hi_b = model.row_bounds[i]
        b_sum = sum(chosen_b.get((i, j), 0) for j in range(model.nC))
        if not (lo_b <= b_sum <= hi_b):
            raise RuntimeError(f"row {r} margin invariant violated: {b_sum} not in [{lo_b},{hi_b}]")
    for j, c in enumerate(C):
        lo_b, hi_b = model.col_bounds[j]
        b_sum = sum(chosen_b.get((i, j), 0) for i in range(model.nR))
        if not (lo_b <= b_sum <= hi_b):
            raise RuntimeError(f"col {c} margin invariant violated: {b_sum} not in [{lo_b},{hi_b}]")

    return RoundingResult(
        ok=True,
        row_keys=R,
        col_keys=C,
        matrix=tuple(matrix_out),
        row_totals=row_totals,
        col_totals=col_totals,
        exact_row_totals={R[i]: model.exact_row_totals[i] for i in range(model.nR)},
        exact_col_totals={C[j]: model.exact_col_totals[j] for j in range(model.nC)},
        total_abs_error=total_error,
        scaled_primary_cost=scaled_primary,
        scale=model.scale,
        tie_break_order=tie_order,
        conflicts=[],
        reason=None,
        diagnostics={
            "method": "lower_bound_min_cost_circulation_plus_lex_weights",
            "cycle_cancellations": cycles,
            "free_cell_count": len(model.free_cells),
            "tie_weight_base": model.big,
            "no_negative_residual_cycle": True,
        },
    )


def round_records(
    records: Sequence[Mapping[str, Any]],
    *,
    row_field: str = "department",
    col_field: str = "resource_pool",
    amount_field: str = "amount",
    **kwargs: Any,
) -> RoundingResult:
    """Operator over a relation represented as an iterable of dicts.

    Returns the :class:`RoundingResult`; the new relation is available via
    ``result.to_records(row_field, col_field, amount_field + "_cents")``.
    """
    records = list(records)
    row_keys: list[Any] = []
    col_keys: list[Any] = []
    seen_r: set[Any] = set()
    seen_c: set[Any] = set()
    matrix: dict[Any, dict[Any, Any]] = {}
    for rec in records:
        r = rec[row_field]
        c = rec[col_field]
        if r not in seen_r:
            seen_r.add(r)
            row_keys.append(r)
            matrix[r] = {}
        if c not in seen_c:
            seen_c.add(c)
            col_keys.append(c)
        if c in matrix[r]:
            raise ValueError(f"duplicate primary key ({r!r}, {c!r}) in records")
        matrix[r][c] = rec[amount_field]
    return round_cost_matrix(
        matrix,
        row_keys=row_keys,
        col_keys=col_keys,
        **kwargs,
    )
