"""Grid-privacy mapping optimizer.

The problem (from the task statement):

* A grid hierarchy is a rooted tree of grid cells; every trajectory references
  *original* (finest) cells.
* Every active original cell (at most 12 by the problem bound) must be mapped,
  once for the whole batch, to exactly one ancestor cell of the hierarchy
  (the cell itself is a valid ancestor).
* After mapping, consecutive equal published cells are merged (run-length
  compression).
* Each trip's published length is estimated as the sum of shortest walkable
  distances between consecutive published cells.
* Every per-trip error must be within the allowed tolerance and every distinct
  published trajectory class must be supported by at least ``k`` distinct
  participants.
* Among all feasible mappings, minimize the total number of hierarchy levels
  dropped (sum of ``level(original) - level(chosen ancestor)`` over active
  cells).

The public JSON surface is documented in ``README.md``; ``solve_dict`` is the
main entry point for programmatic/CLI use.
"""

from __future__ import annotations

import heapq
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "GridPrivacyError",
    "InputError",
    "ActiveCellLimitError",
    "Hierarchy",
    "HNode",
    "Trip",
    "Dataset",
    "DistanceTable",
    "SolveConfig",
    "SolveResult",
    "published_cell_distance",
    "solve_dict",
    "solve_dataset",
    "build_dataset",
    "load_payload",
]

_EPS = 1e-9


def _to_float(value: Any, what: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{what} must be numeric, got {value!r}") from exc


class GridPrivacyError(Exception):
    """Base class for errors raised by this package."""


class InputError(GridPrivacyError):
    """The input payload is malformed or inconsistent."""


class ActiveCellLimitError(GridPrivacyError):
    """More than ``max_active_cells`` distinct active original cells."""


# ---------------------------------------------------------------------------
# Hierarchy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HNode:
    id: str
    parent: str | None
    level: int
    depth: int
    children: tuple[str, ...]


class Hierarchy:
    """A rooted tree of grid cells with explicit or depth-derived levels."""

    def __init__(self, nodes: Sequence[Mapping[str, Any]]):
        if not nodes:
            raise InputError("hierarchy.nodes must not be empty")
        raw: dict[str, dict[str, Any]] = {}
        for spec in nodes:
            nid = spec.get("id")
            if nid is None:
                raise InputError("every hierarchy node needs an 'id'")
            nid = str(nid)
            if nid in raw:
                raise InputError(f"duplicate hierarchy node id: {nid!r}")
            parent = spec.get("parent", None)
            if parent is not None:
                parent = str(parent)
            raw[nid] = {"id": nid, "parent": parent, "level": spec.get("level")}

        for nid, spec in raw.items():
            p = spec["parent"]
            if p is not None and p not in raw:
                raise InputError(f"node {nid!r} references unknown parent {p!r}")

        roots = [nid for nid, s in raw.items() if s["parent"] is None]
        if len(roots) != 1:
            raise InputError(
                f"grid hierarchy must be a single rooted tree; found roots {roots}"
            )
        self.root = roots[0]

        children: dict[str, list[str]] = {nid: [] for nid in raw}
        for nid, spec in raw.items():
            p = spec["parent"]
            if p is not None:
                children[p].append(nid)
        for nid in children:
            children[nid].sort()

        # Depth-first traversal from the root; detect cycles / unreachable nodes.
        depth: dict[str, int] = {}
        order: list[str] = []
        stack = [self.root]
        seen: set[str] = set()
        while stack:
            nid = stack.pop()
            if nid in seen:
                raise InputError(f"cycle detected at hierarchy node {nid!r}")
            seen.add(nid)
            d = depth.get(nid, 0)
            depth[nid] = d
            order.append(nid)
            for ch in reversed(children[nid]):
                depth[ch] = d + 1
                stack.append(ch)
        if len(seen) != len(raw):
            unreachable = sorted(set(raw) - seen)
            raise InputError(f"hierarchy nodes unreachable from root: {unreachable}")

        explicit_levels = [s["level"] is not None for s in raw.values()]
        if any(explicit_levels) and not all(explicit_levels):
            raise InputError(
                "if 'level' is given for one hierarchy node it must be given for all"
            )
        if all(explicit_levels):
            levels = {nid: int(s["level"]) for nid, s in raw.items()}
            for nid in order:
                p = raw[nid]["parent"]
                if p is not None and levels[nid] <= levels[p]:
                    raise InputError(
                        f"hierarchy levels must strictly increase toward finer cells: "
                        f"parent {p!r} level {levels[p]} >= child {nid!r} level "
                        f"{levels[nid]}"
                    )
        else:
            levels = dict(depth)

        self.nodes: dict[str, HNode] = {
            nid: HNode(
                id=nid,
                parent=raw[nid]["parent"],
                level=levels[nid],
                depth=depth[nid],
                children=tuple(children[nid]),
            )
            for nid in raw
        }
        self._leaf_sets: dict[str, frozenset[str]] = {}
        for nid in reversed(order):  # children appear after parent in DFS order
            node = self.nodes[nid]
            if not node.children:
                self._leaf_sets[nid] = frozenset({nid})
            else:
                leaves: set[str] = set()
                for ch in node.children:
                    leaves |= self._leaf_sets[ch]
                self._leaf_sets[nid] = frozenset(leaves)

        self._chains: dict[str, tuple[str, ...]] = {}

    def __contains__(self, nid: str) -> bool:
        return nid in self.nodes

    def leaf_set(self, nid: str) -> frozenset[str]:
        return self._leaf_sets[nid]

    def chain(self, nid: str) -> tuple[str, ...]:
        """Chain ``(cell, parent, ..., root)``: mapping domain, finest first."""
        if nid not in self._chains:
            chain: list[str] = []
            cur: str | None = nid
            while cur is not None:
                chain.append(cur)
                cur = self.nodes[cur].parent
            self._chains[nid] = tuple(chain)
        return self._chains[nid]

    def dropped_levels(self, original: str, ancestor: str) -> int:
        return self.nodes[original].level - self.nodes[ancestor].level


# ---------------------------------------------------------------------------
# Distance table (shortest walkable paths over original grid points)
# ---------------------------------------------------------------------------


class DistanceTable:
    """All-pairs shortest-path distances on a weighted undirected walk graph."""

    def __init__(self, ids: Sequence[str], edges: Sequence[tuple[str, str, float]]):
        self.ids: tuple[str, ...] = tuple(dict.fromkeys(str(i) for i in ids))
        self.index: dict[str, int] = {nid: i for i, nid in enumerate(self.ids)}
        n = len(self.ids)
        adj: dict[str, list[tuple[str, float]]] = {nid: [] for nid in self.ids}
        for a, b, w in edges:
            a, b = str(a), str(b)
            if a not in self.index or b not in self.index:
                raise InputError(
                    f"walk edge references unknown original cell {a!r}/{b!r}"
                )
            if w < 0:
                raise InputError("walk edge weights must be non-negative")
            adj[a].append((b, float(w)))
            adj[b].append((a, float(w)))

        # Dijkstra from every original cell (the grid graphs here are small).
        self._d: list[list[float]] = [[math.inf] * n for _ in range(n)]
        for src, s in enumerate(self.ids):
            dist = [math.inf] * n
            dist[src] = 0.0
            heap: list[tuple[float, int]] = [(0.0, src)]
            while heap:
                d, u = heapq.heappop(heap)
                if d > dist[u] + _EPS:
                    continue
                for v, w in adj[self.ids[u]]:
                    nd = d + w
                    vi = self.index[v]
                    if nd + _EPS < dist[vi]:
                        dist[vi] = nd
                        heapq.heappush(heap, (nd, vi))
            self._d[src] = dist

    def dist(self, a: str, b: str) -> float:
        if a == b:
            return 0.0
        ia, ib = self.index.get(str(a)), self.index.get(str(b))
        if ia is None or ib is None:
            raise InputError(f"distance requested for unknown original cell {a!r}/{b!r}")
        return self._d[ia][ib]

    def is_reachable(self, a: str, b: str) -> bool:
        return math.isfinite(self.dist(a, b))


# ---------------------------------------------------------------------------
# Input normalization
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Trip:
    trip_id: str
    participant: str
    cells: tuple[str, ...]
    length: float | None = None
    source_index: int = 0


def _split_pair_key(key: str) -> tuple[str, str] | None:
    for sep in ("|", "->", ",", ":"):
        if sep in key:
            a, b = key.split(sep, 1)
            return a.strip(), b.strip()
    return None


def _as_str_list(value: Any, what: str) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise InputError(f"{what} must be a list of cell ids")
    out: list[str] = []
    for item in value:
        if isinstance(item, Mapping):
            cid = item.get("cell", item.get("id", item.get("cell_id")))
            if cid is None:
                raise InputError(f"{what} record missing cell id: {item!r}")
            out.append(str(cid))
        else:
            out.append(str(item))
    return out


def parse_trips(payload: Mapping[str, Any], hierarchy: Hierarchy) -> tuple[Trip, ...]:
    """Normalize either ``trajectories`` or flat ``records`` into Trip objects.

    Supported shapes::

        {"trajectories": [
            {"trip_id": "t1", "participant": "p1",
             "cells": ["c1", "c2", "c1"], "length": 12.5}
        ]}

        {"records": [
            {"participant": "p1", "trip_id": "t1", "cell": "c1", "order": 0}
        ]}

    ``order`` (or ``seq``/``time``) sorts records inside a trip; without it the
    original list order is preserved. Consecutive duplicate cells are NOT
    removed here — compression happens after mapping, and duplicate original
    records contribute zero-length segments anyway.
    """
    trips: list[Trip] = []

    raw_traj = payload.get("trajectories")
    if raw_traj is not None:
        if not isinstance(raw_traj, Sequence) or isinstance(raw_traj, (str, bytes)):
            raise InputError("'trajectories' must be a list")
        for idx, spec in enumerate(raw_traj):
            if not isinstance(spec, Mapping):
                raise InputError(f"trajectory #{idx} must be an object")
            trip_id = str(spec.get("trip_id", spec.get("id", f"trip-{idx}")))
            participant = str(spec.get("participant", spec.get("user", trip_id)))
            cells_value = spec.get("cells", spec.get("trajectory", spec.get("path")))
            if cells_value is None and "records" in spec:
                cells_value = spec["records"]
            cells = tuple(_as_str_list(cells_value, f"trajectory {trip_id!r} cells"))
            length = spec.get("length", spec.get("original_length"))
            if length is not None:
                length = _to_float(length, f"trajectory {trip_id!r} length")
            trips.append(
                Trip(trip_id, participant, cells, length, source_index=idx)
            )

    raw_records = payload.get("records")
    if raw_records is not None:
        if not isinstance(raw_records, Sequence) or isinstance(raw_records, (str, bytes)):
            raise InputError("'records' must be a list")
        groups: dict[tuple[str, str], list[tuple[float, int, str]]] = {}
        group_order: list[tuple[str, str]] = []
        for pos, rec in enumerate(raw_records):
            if not isinstance(rec, Mapping):
                raise InputError(f"record #{pos} must be an object")
            participant = str(rec.get("participant", rec.get("user", "unknown")))
            trip_id = str(rec.get("trip_id", rec.get("trip", f"trip-{participant}")))
            cid = rec.get("cell", rec.get("cell_id", rec.get("id")))
            if cid is None:
                raise InputError(f"record #{pos} missing 'cell': {rec!r}")
            order_val = rec.get("order", rec.get("seq", rec.get("sequence")))
            sort_key = (_to_float(order_val, f"record #{pos} order")
                        if order_val is not None else float(pos))
            key = (participant, trip_id)
            if key not in groups:
                groups[key] = []
                group_order.append(key)
            groups[key].append((sort_key, pos, str(cid)))
        for gidx, key in enumerate(group_order):
            participant, trip_id = key
            rows = sorted(groups[key], key=lambda r: (r[0], r[1]))
            cells = tuple(r[2] for r in rows)
            # Keep the caller's trip id when records are the only input shape;
            # disambiguate when 'trajectories' and 'records' are both supplied.
            out_trip_id = trip_id if raw_traj is None else f"record:{gidx}:{trip_id}"
            trips.append(
                Trip(
                    trip_id=out_trip_id,
                    participant=participant,
                    cells=cells,
                    length=None,
                    source_index=10_000 + gidx,
                )
            )

    if not trips:
        raise InputError(
            "no trajectories found: provide 'trajectories' or 'records'"
        )

    for trip in trips:
        if not trip.cells:
            raise InputError(f"trip {trip.trip_id!r} has empty cells")
        for cid in trip.cells:
            if cid not in hierarchy:
                raise InputError(
                    f"trip {trip.trip_id!r} references cell {cid!r} "
                    f"which is not in the hierarchy"
                )
    return tuple(trips)


def _extract_distance_inputs(
    payload: Mapping[str, Any],
    hierarchy: Hierarchy,
    trips: Sequence[Trip],
) -> tuple[DistanceTable, dict[tuple[str, str], float]]:
    active = sorted({c for t in trips for c in t.cells})
    universe = set(hierarchy.nodes) | set(active)
    edges: list[tuple[str, str, float]] = []

    def add_pair(a: Any, b: Any, w: Any, where: str) -> None:
        if a is None or b is None:
            raise InputError(f"{where}: pair needs both endpoints")
        try:
            wf = float(w)
        except (TypeError, ValueError) as exc:
            raise InputError(f"{where}: bad weight {w!r}") from exc
        edges.append((str(a), str(b), wf))
        universe.add(str(a))
        universe.add(str(b))

    # Weighted walk graph edges.
    for key in ("walk_edges", "edges", "graph_edges"):
        raw_edges = payload.get(key)
        if raw_edges is None:
            continue
        if not isinstance(raw_edges, Sequence) or isinstance(raw_edges, (str, bytes)):
            raise InputError(f"'{key}' must be a list of edge objects")
        for i, e in enumerate(raw_edges):
            if not isinstance(e, Mapping):
                raise InputError(f"{key}[{i}] must be an object")
            a = e.get("u", e.get("a", e.get("from", e.get("source"))))
            b = e.get("v", e.get("b", e.get("to", e.get("target"))))
            w = e.get("w", e.get("weight", e.get("distance", e.get("length", 1.0))))
            add_pair(a, b, w, f"{key}[{i}]")

    # Explicit pairwise shortest distances as weighted links.
    for key in ("pair_distances", "distances"):
        raw_pairs = payload.get(key)
        if raw_pairs is None:
            continue
        if isinstance(raw_pairs, Mapping):
            # Nested {a: {b: d}} or flat {"a|b": d}.
            for a, row in raw_pairs.items():
                if isinstance(row, Mapping):
                    for b, d in row.items():
                        add_pair(a, b, d, f"{key}[{a!r}->{b!r}]")
                else:
                    parsed = _split_pair_key(str(a))
                    if parsed is not None:
                        pa, pb = parsed
                        add_pair(pa, pb, row, f"{key}[{a!r}]")
            continue
        if isinstance(raw_pairs, Sequence) and not isinstance(raw_pairs, (str, bytes)):
            for i, p in enumerate(raw_pairs):
                if isinstance(p, Mapping):
                    a = p.get("a", p.get("u"))
                    b = p.get("b", p.get("v"))
                    d = p.get("d", p.get("distance", p.get("length", p.get("w"))))
                    add_pair(a, b, d, f"{key}[{i}]")

    # Matrix / nested-dict original distance table.
    for key in ("original_distances", "distance_matrix", "original_distance_matrix"):
        table = payload.get(key)
        if table is None:
            continue
        order: Sequence[Any] | None = None
        matrix: Sequence[Sequence[Any]] | None = None
        if isinstance(table, Mapping):
            order = table.get("cell_order", table.get("order", table.get("cells")))
            matrix = table.get("matrix", table.get("values", table.get("distances")))
            if matrix is None:
                # Nested mapping {a: {b: d}}.
                for a, row in table.items():
                    if isinstance(row, Mapping):
                        for b, d in row.items():
                            add_pair(a, b, d, f"{key}[{a!r}->{b!r}]")
                continue
        elif isinstance(table, Sequence):
            matrix = table
        if order is None:
            raise InputError(
                f"{key} matrix form requires 'cell_order' (or 'order')"
            )
        order_ids = [str(x) for x in order]
        if len(order_ids) != len(matrix):
            raise InputError(f"{key}: cell_order length does not match matrix rows")
        for i, row in enumerate(matrix):
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
                raise InputError(f"{key} matrix row {i} must be a list")
            if len(row) != len(order_ids):
                raise InputError(f"{key} matrix row {i} width mismatch")
            for j, val in enumerate(row):
                if val is None:
                    continue
                try:
                    fv = float(val)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and i != j:
                    add_pair(order_ids[i], order_ids[j], fv, f"{key}[{i},{j}]")

    # Flat "a|b": d mapping (rare but convenient).
    flat = payload.get("distance_map")
    if isinstance(flat, Mapping):
        for pair_key, d in flat.items():
            parsed = _split_pair_key(str(pair_key))
            if parsed is not None:
                a, b = parsed
                add_pair(a, b, d, f"distance_map[{pair_key!r}]")

    if not edges:
        # No distance information at all: identity metric on unit adjacency?
        # The statement always supplies 原格点间路程; fail loudly instead of
        # silently inventing distances.
        raise InputError(
            "no original-cell distance data: provide 'walk_edges' or an "
            "'original_distances' table"
        )

    ids = sorted(universe)
    table = DistanceTable(ids, edges)

    # Optional explicit distances between *published* (hierarchy) cells.
    overrides: dict[tuple[str, str], float] = {}
    pub_raw = payload.get("published_distances")
    if isinstance(pub_raw, Sequence):
        for i, p in enumerate(pub_raw):
            if not isinstance(p, Mapping):
                raise InputError(f"published_distances[{i}] must be an object")
            a = p.get("a", p.get("u"))
            b = p.get("b", p.get("v"))
            d = p.get("d", p.get("distance", p.get("length", p.get("w"))))
            if a is None or b is None or d is None:
                raise InputError(f"published_distances[{i}] needs a,b,d")
            key = tuple(sorted((str(a), str(b))))
            overrides[key] = float(d)
    elif isinstance(pub_raw, Mapping):
        for pair_key, d in pub_raw.items():
            parsed = _split_pair_key(str(pair_key))
            if parsed is not None:
                a, b = parsed
                overrides[tuple(sorted((a, b)))] = float(d)

    return table, overrides


def build_dataset(payload: Mapping[str, Any]) -> Dataset:
    """Parse a JSON-compatible payload into a validated :class:`Dataset`."""
    if not isinstance(payload, Mapping):
        raise InputError("payload must be a JSON object")
    hier_raw = payload.get("hierarchy", payload.get("grid_hierarchy"))
    if hier_raw is None:
        raise InputError("payload missing 'hierarchy'")
    if isinstance(hier_raw, Mapping) and "nodes" in hier_raw:
        nodes = hier_raw["nodes"]
    elif isinstance(hier_raw, Sequence):
        nodes = hier_raw
    else:
        raise InputError("'hierarchy' must be {'nodes': [...]} or a node list")
    hierarchy = Hierarchy(nodes)
    trips = parse_trips(payload, hierarchy)
    distances, overrides = _extract_distance_inputs(payload, hierarchy, trips)
    return Dataset(
        hierarchy=hierarchy,
        trips=trips,
        distances=distances,
        published_overrides=overrides,
        name=str(payload.get("name", "") or ""),
    )


@dataclass(frozen=True)
class Dataset:
    hierarchy: Hierarchy
    trips: tuple[Trip, ...]
    distances: DistanceTable
    published_overrides: dict[tuple[str, str], float] = field(default_factory=dict)
    name: str = ""


# ---------------------------------------------------------------------------
# Configuration and result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SolveConfig:
    k: int = 1
    error_absolute: float = 0.0
    error_relative: float = 0.0
    max_active_cells: int | None = 12

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "SolveConfig":
        k = payload.get("k", payload.get("min_participants", payload.get("k_anonymity", 1)))
        try:
            k = int(k)
        except (TypeError, ValueError) as exc:
            raise InputError(f"'k' must be an integer, got {k!r}") from exc
        if k < 1:
            raise InputError("participant threshold 'k' must be >= 1")

        abs_tol = 0.0
        rel_tol = 0.0
        et = payload.get("error_tolerance", payload.get("allowed_error", 0.0))
        if isinstance(et, Mapping):
            abs_tol = _to_float(et.get("absolute", et.get("abs", 0.0)) or 0.0,
                                "error_tolerance.absolute")
            rel_tol = _to_float(et.get("relative", et.get("rel", 0.0)) or 0.0,
                                "error_tolerance.relative")
        elif et is not None:
            abs_tol = _to_float(et, "error_tolerance")
        if "error_absolute" in payload:
            abs_tol = _to_float(payload["error_absolute"], "error_absolute")
        if "error_relative" in payload:
            rel_tol = _to_float(payload["error_relative"], "error_relative")
        if abs_tol < 0 or rel_tol < 0:
            raise InputError("error tolerances must be non-negative")

        mac = payload.get("max_active_cells", 12)
        if mac is None:
            max_active = None
        else:
            try:
                max_active = int(mac)
            except (TypeError, ValueError) as exc:
                raise InputError(
                    f"'max_active_cells' must be an integer or null, got {mac!r}"
                ) from exc
            if max_active < 1:
                raise InputError("'max_active_cells' must be >= 1 or null")
        return cls(k=k, error_absolute=abs_tol, error_relative=rel_tol,
                   max_active_cells=max_active)

    def allowed_deviation(self, original_length: float) -> float:
        return self.error_absolute + self.error_relative * max(0.0, original_length)


@dataclass
class TripReport:
    trip_id: str
    participant: str
    original_cells: list[str]
    published_cells: list[str]
    original_length: float
    estimated_length: float
    absolute_error: float
    error_ok: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "trip_id": self.trip_id,
            "participant": self.participant,
            "original_cells": self.original_cells,
            "published_cells": self.published_cells,
            "original_length": round(self.original_length, 12),
            "estimated_length": round(self.estimated_length, 12),
            "absolute_error": round(self.absolute_error, 12),
            "error_ok": self.error_ok,
        }


@dataclass
class ClassReport:
    sequence: list[str]
    trip_ids: list[str]
    participants: list[str]
    participant_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "trip_ids": self.trip_ids,
            "participants": self.participants,
            "participant_count": self.participant_count,
        }


@dataclass
class SolveResult:
    status: str  # "optimal" | "infeasible"
    reason: str | None
    k: int
    mapping: dict[str, str]
    dropped_levels: int | None
    active_cells: list[str]
    trip_reports: list[TripReport]
    classes: list[ClassReport]
    total_participants: int
    nodes_visited: int
    leaves_evaluated: int
    search_passes: int
    config: SolveConfig

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "k": self.k,
            "objective": {
                "dropped_levels": self.dropped_levels,
                "active_cell_count": len(self.active_cells),
                "active_cells": self.active_cells,
            },
            "mapping": self.mapping,
            "published_trajectories": [t.to_dict() for t in self.trip_reports],
            "classes": [
                {
                    **c.to_dict(),
                    "satisfies_k": c.participant_count >= self.k,
                }
                for c in self.classes
            ],
            "global": {
                "total_distinct_participants": self.total_participants,
                "class_count": len(self.classes),
                "all_per_trip_errors_ok": all(t.error_ok for t in self.trip_reports),
                "all_classes_satisfy_k": all(
                    c.participant_count >= self.k for c in self.classes
                ),
            },
            "search": {
                "nodes_visited": self.nodes_visited,
                "leaves_evaluated": self.leaves_evaluated,
                "search_passes": self.search_passes,
            },
        }


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------


def published_cell_distance(
    dataset: Dataset,
    a: str,
    b: str,
    cache: dict[tuple[str, str], float] | None = None,
) -> float:
    """Shortest walkable distance between two published hierarchy cells.

    Default derivation (the one determined by the stated inputs): a hierarchy
    cell is a region containing its leaf (original) cells, so the shortest
    walkable route between two published cells is the minimum original-cell
    shortest-path distance over their leaf sets. Explicit
    ``published_distances`` override the derivation.
    """
    if a == b:
        return 0.0
    key = tuple(sorted((str(a), str(b))))
    if cache is not None:
        cached = cache.get(key)
        if cached is not None:
            return cached
    override = dataset.published_overrides.get(key)
    if override is not None:
        if cache is not None:
            cache[key] = override
        return override
    h = dataset.hierarchy
    best = math.inf
    for la in h.leaf_set(a):
        for lb in h.leaf_set(b):
            d = dataset.distances.dist(la, lb)
            if d < best:
                best = d
                if best == 0.0:
                    break
        if best == 0.0:
            break
    if cache is not None:
        cache[key] = best
    return best


class _Search:
    def __init__(self, dataset: Dataset, config: SolveConfig):
        self.ds = dataset
        self.cfg = config
        h = dataset.hierarchy

        self.active: list[str] = sorted({c for t in dataset.trips for c in t.cells})
        n_active = len(self.active)
        if config.max_active_cells is not None and n_active > config.max_active_cells:
            raise ActiveCellLimitError(
                f"found {n_active} active original cells; the problem bound is "
                f"{config.max_active_cells}. Pass max_active_cells=null or a larger "
                f"value to solve an out-of-bound instance explicitly."
            )
        self.n = n_active
        self.cell_pos = {c: i for i, c in enumerate(self.active)}

        self.dom: list[tuple[str, ...]] = [h.chain(c) for c in self.active]
        self.cost: list[tuple[int, ...]] = [
            tuple(h.dropped_levels(self.active[i], node) for node in self.dom[i])
            for i in range(self.n)
        ]
        self.max_budget = sum(c[-1] for c in self.cost)

        self.node_ids: list[str] = sorted(h.nodes)
        self.node_pos = {nid: i for i, nid in enumerate(self.node_ids)}

        self.trip_cell_pos: list[tuple[int, ...]] = [
            tuple(self.cell_pos[c] for c in trip.cells) for trip in dataset.trips
        ]
        self.orig_len: list[float] = []
        for trip in dataset.trips:
            if trip.length is not None:
                self.orig_len.append(float(trip.length))
            else:
                total = 0.0
                for a, b in zip(trip.cells, trip.cells[1:]):
                    total += dataset.distances.dist(a, b)
                self.orig_len.append(total)

        self._pub_cache: dict[tuple[str, str], float] = {}
        # Lower error bound per trip (est must stay >= orig - allowed). If the
        # bound is <= 0 the non-negative published length can never violate it.
        self._error_lower: list[float] = [
            self.orig_len[t] - self.cfg.allowed_deviation(self.orig_len[t])
            for t in range(len(dataset.trips))
        ]
        self.nodes_visited = 0
        self.leaves_evaluated = 0
        self.search_passes = 1
        self.best_cost: int | None = None
        self.best_choices: tuple[int, ...] | None = None

    # -- distance between published cells ----------------------------------

    def pub_distance(self, a: str, b: str) -> float:
        return published_cell_distance(self.ds, a, b, self._pub_cache)

    def _seq_of(self, trip_i: int, choices: Sequence[int]) -> tuple[int, ...]:
        """Map + consecutive merge, returning node-position tuples."""
        seq: list[int] = []
        prev = -1
        for cell_i in self.trip_cell_pos[trip_i]:
            node_id = self.dom[cell_i][choices[cell_i]]
            np = self.node_pos[node_id]
            if np != prev:
                seq.append(np)
                prev = np
        return tuple(seq)

    def _seq_length(self, seq: Sequence[int]) -> float:
        total = 0.0
        for x, y in zip(seq, seq[1:]):
            total += self.pub_distance(self.node_ids[x], self.node_ids[y])
        return total

    def _error_ok(self, pub: float, orig: float) -> bool:
        tol = self.cfg.allowed_deviation(orig)
        return abs(pub - orig) <= tol + _EPS * max(1.0, abs(pub), abs(orig))

    # -- full evaluation ----------------------------------------------------

    def evaluate(self, choices: Sequence[int]) -> dict[str, Any]:
        pub_lens: list[float] = []
        seqs: list[tuple[int, ...]] = []
        for t in range(len(self.ds.trips)):
            seq = self._seq_of(t, choices)
            seqs.append(seq)
            pub_lens.append(self._seq_length(seq))

        class_participants: dict[tuple[int, ...], set[str]] = {}
        class_trips: dict[tuple[int, ...], list[int]] = {}
        for t, seq in enumerate(seqs):
            participant = self.ds.trips[t].participant
            class_participants.setdefault(seq, set()).add(participant)
            class_trips.setdefault(seq, []).append(t)

        error_ok = all(
            self._error_ok(pub_lens[t], self.orig_len[t])
            for t in range(len(self.ds.trips))
        )
        anon_ok = all(len(ps) >= self.cfg.k for ps in class_participants.values())
        cost = sum(self.cost[i][choices[i]] for i in range(self.n))
        return {
            "cost": cost,
            "pub_lens": pub_lens,
            "seqs": seqs,
            "class_participants": class_participants,
            "class_trips": class_trips,
            "error_ok": error_ok,
            "anon_ok": anon_ok,
        }

    # -- monotonicity pruning for the per-trip error constraint -------------

    def _prefix_error_possible(self, depth: int, choices: Sequence[int]) -> bool:
        """Sound prune for the derived (leaf-min) distance model.

        At DFS depth ``depth``, cells ``0..depth-1`` are fixed; every later
        cell is tentatively mapped to itself (the finest possible choice).
        Because published length is monotone non-increasing as mappings get
        coarser (proved in module docs/tests), this virtual assignment gives
        the *maximum* achievable estimated length for every trip in the current
        subtree. If even that is below the error lower bound, the subtree is
        impossible.
        """
        if self.ds.published_overrides:
            return True  # arbitrary override distances may break monotonicity
        # If every trip's error lower bound is non-positive, no completion can
        # violate the error constraint through underestimation; skip the scan.
        if all(lb <= _EPS for lb in self._error_lower):
            return True
        virtual = [0] * self.n
        for i in range(depth):
            virtual[i] = choices[i]
        for t, orig in enumerate(self.orig_len):
            lower = self._error_lower[t]
            if lower <= _EPS:
                continue
            est_max = self._seq_length(self._seq_of(t, virtual))
            if est_max < lower - _EPS * max(1.0, abs(orig), abs(est_max)):
                return False
        return True

    # -- branch-and-bound DFS ----------------------------------------------
    #
    # Cells are fixed in sorted active-cell order; each cell's candidate
    # ancestors are visited finest-first (choice index = chain position,
    # cost non-decreasing). The whole product is explored exactly once; a
    # subtree is pruned only when (a) the sound monotone error test proves no
    # completion can meet a per-trip lower bound, or (b) its prefix cost
    # already exceeds the best feasible cost found. Among equal-cost feasible
    # assignments the lexicographically smallest choice tuple is retained,
    # giving deterministic canonical output.

    def _bnb(self, i: int, used: int, choices: list[int]) -> None:
        self.nodes_visited += 1
        if i == self.n:
            self.leaves_evaluated += 1
            ev = self.evaluate(choices)
            if ev["error_ok"] and ev["anon_ok"]:
                ch = tuple(choices)
                cost = int(ev["cost"])
                if (
                    self.best_cost is None
                    or cost < self.best_cost
                    or (
                        cost == self.best_cost
                        and (self.best_choices is None or ch < self.best_choices)
                    )
                ):
                    self.best_cost = cost
                    self.best_choices = ch
            return

        # Every remaining choice adds non-negative cost; a prefix whose cost
        # is already above the incumbent cannot contain a better solution.
        if self.best_cost is not None and used > self.best_cost:
            return

        if not self._prefix_error_possible(i, choices):
            return

        for j, c in enumerate(self.cost[i]):
            choices[i] = j
            self._bnb(i + 1, used + c, choices)
        choices[i] = -1

    def solve(self) -> SolveResult:
        all_participants = {t.participant for t in self.ds.trips}
        total_people = len(all_participants)
        if total_people < self.cfg.k:
            return self._infeasible(
                "participant_threshold_unreachable",
                f"only {total_people} distinct participants exist but k={self.cfg.k}",
            )

        choices = [-1] * self.n
        self._bnb(0, 0, choices)
        if self.best_choices is None:
            return self._infeasible(
                "no_mapping_satisfies_constraints",
                "no mapping within the hierarchy satisfies every per-trip error "
                "constraint and the participant threshold",
                total_people=total_people,
            )
        return self._build_optimal(self.best_choices, total_people)

    # -- result assembly ----------------------------------------------------

    def _infeasible(
        self, reason: str, message: str, total_people: int | None = None
    ) -> SolveResult:
        return SolveResult(
            status="infeasible",
            reason=f"{reason}: {message}",
            k=self.cfg.k,
            mapping={},
            dropped_levels=None,
            active_cells=list(self.active),
            trip_reports=[],
            classes=[],
            total_participants=len({t.participant for t in self.ds.trips})
            if total_people is None
            else total_people,
            nodes_visited=self.nodes_visited,
            leaves_evaluated=self.leaves_evaluated,
            search_passes=self.search_passes,
            config=self.cfg,
        )

    def _build_optimal(self, choices: Sequence[int], total_people: int) -> SolveResult:
        ev = self.evaluate(choices)
        mapping = {
            self.active[i]: self.dom[i][choices[i]] for i in range(self.n)
        }

        trip_reports: list[TripReport] = []
        for t, trip in enumerate(self.ds.trips):
            seq_pos = ev["seqs"][t]
            pub_ids = [self.node_ids[p] for p in seq_pos]
            pub_len = ev["pub_lens"][t]
            orig = self.orig_len[t]
            err = abs(pub_len - orig)
            trip_reports.append(
                TripReport(
                    trip_id=trip.trip_id,
                    participant=trip.participant,
                    original_cells=list(trip.cells),
                    published_cells=pub_ids,
                    original_length=orig,
                    estimated_length=pub_len,
                    absolute_error=err,
                    error_ok=self._error_ok(pub_len, orig),
                )
            )

        classes: list[ClassReport] = []
        for seq_pos, trip_ids in ev["class_trips"].items():
            seq_ids = [self.node_ids[p] for p in seq_pos]
            participants = sorted(ev["class_participants"][seq_pos])
            ordered_trip_ids = [self.ds.trips[t].trip_id for t in trip_ids]
            classes.append(
                ClassReport(
                    sequence=seq_ids,
                    trip_ids=ordered_trip_ids,
                    participants=participants,
                    participant_count=len(participants),
                )
            )
        classes.sort(key=lambda c: tuple(c.sequence))

        return SolveResult(
            status="optimal",
            reason=None,
            k=self.cfg.k,
            mapping=mapping,
            dropped_levels=int(ev["cost"]),
            active_cells=list(self.active),
            trip_reports=trip_reports,
            classes=classes,
            total_participants=total_people,
            nodes_visited=self.nodes_visited,
            leaves_evaluated=self.leaves_evaluated,
            search_passes=self.search_passes,
            config=self.cfg,
        )


def solve_dataset(dataset: Dataset, config: SolveConfig | None = None) -> SolveResult:
    """Solve the mapping optimization for an already-parsed :class:`Dataset`."""
    if config is None:
        config = SolveConfig()
    return _Search(dataset, config).solve()


def solve_dict(payload: Mapping[str, Any], config: SolveConfig | None = None) -> dict[str, Any]:
    """Parse a JSON-compatible payload, solve, and return a JSON-safe dict."""
    dataset = build_dataset(payload)
    if config is None:
        config = SolveConfig.from_payload(payload)
    result = solve_dataset(dataset, config)
    return result.to_dict()


def load_payload(path: str) -> dict[str, Any]:
    """Load a JSON payload from ``path`` (utf-8)."""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
