"""Passage preservation and endpoint-connectivity checks.

A mandatory public passage is an ordered integer polyline.  A candidate
published fence preserves it when:

1. no edge of the candidate outer ring crosses or overlaps a passage segment
   (the fence must not sever the corridor);
2. no open part of a passage segment lies inside the published solid
   ``outer \\ holes`` (the fence must not cover the corridor);
3. the two passage ends remain linked through the chain of valid segments
   (a union-find over the polyline vertices).

All tests are exact (integer predicates plus ``Fraction`` interval midpoints).

The module also provides :func:`lattice_connected`, an independent exact
unit-lattice reachability probe used by the test suite as a cross-check of
endpoint connectivity in public space.
"""

from __future__ import annotations

from collections import deque
from fractions import Fraction
from typing import Sequence

from .geometry import (
    COLLINEAR_OVERLAP,
    ENDPOINT_TOUCH,
    NO_INTERSECTION,
    PROPER_CROSS,
    Point,
    intersection_parameter,
    point_in_ring,
    segment_intersection_kind,
    segment_boundary_intersections,
)
from .model import Passage, PassageReport, Ring


def point_in_solid(p: Sequence[object], outer: Ring, holes: Sequence[Ring] = ()) -> bool:
    """True iff ``p`` is in the *interior* of the fenced solid.

    The solid is the outer ring interior minus the retained holes.  Points on
    any ring boundary (outer fence or hole edge) are boundary, not strict
    interior, and therefore return False.
    """
    if point_in_ring(p, outer) != "inside":
        return False
    for h in holes:
        if point_in_ring(p, h) != "outside":
            # Strictly inside a hole or on its boundary -> not solid interior.
            return False
    return True


def point_public(p: Sequence[object], outer: Ring, holes: Sequence[Ring] = ()) -> bool:
    """Public domain = outside/on the outer fence or inside/on a retained hole."""
    if point_in_ring(p, outer) != "inside":
        return True
    for h in holes:
        if point_in_ring(p, h) in ("inside", "boundary"):
            return True
    return False


def _passage_segment_fence_crossed(
    a: Point, b: Point, outer: Ring
) -> bool:
    """Whether outer fence geometry meets the interior of passage segment ab."""
    n = len(outer)
    for i in range(n):
        c, d = outer[i], outer[(i + 1) % n]
        kind = segment_intersection_kind(a, b, c, d)
        if kind == NO_INTERSECTION:
            continue
        if kind in (PROPER_CROSS, COLLINEAR_OVERLAP):
            return True
        # Endpoint / T contact: severance only if the contact happens in the
        # interior of the passage segment (a passage end touching the fence is
        # treated as a gate-like contact and is allowed).
        t = intersection_parameter(a, b, c, d)
        if t is not None and 0 < t < 1:
            return True
        for p in (c, d):
            if _point_is_interior_of_segment(p, a, b):
                return True
    return False


def _point_is_interior_of_segment(p: Sequence[object], a: Point, b: Point) -> bool:
    if a[0] == b[0] and a[1] == b[1]:
        return False
    from .geometry import cross, on_segment

    if cross(a, b, p) != 0 or not on_segment(a, b, p):
        return False
    if p == a or p == b:
        return False
    return True


def _passage_segment_covered(
    a: Point, b: Point, outer: Ring, holes: Sequence[Ring]
) -> bool:
    """Whether any open sub-interval of ab lies inside the fenced solid."""
    rings = [outer, *holes]
    ts: list[Fraction] = [Fraction(0), Fraction(1)]
    for ring in rings:
        ts.extend(segment_boundary_intersections(a, b, ring))
    ts = sorted(set(ts))
    for t0, t1 in zip(ts, ts[1:]):
        if t1 <= t0:
            continue
        tm = (t0 + t1) / 2
        pm = (
            a[0] + tm * (b[0] - a[0]),
            a[1] + tm * (b[1] - a[1]),
        )
        if point_in_solid(pm, outer, holes):
            return True
    # Also check the segment endpoints themselves (strict solid classification).
    return point_in_solid(a, outer, holes) or point_in_solid(b, outer, holes)


def check_passage(
    passage: Passage,
    outer: Ring,
    holes: Sequence[Ring] = (),
) -> PassageReport:
    """Evaluate one passage against a candidate output outer ring."""
    pts = passage.points
    m = len(pts) - 1
    crossed: list[int] = []
    covered: list[int] = []
    valid_link: list[bool] = []

    for i in range(m):
        a, b = pts[i], pts[i + 1]
        is_crossed = _passage_segment_fence_crossed(a, b, outer)
        is_covered = _passage_segment_covered(a, b, outer, holes)
        if is_crossed:
            crossed.append(i)
        if is_covered:
            covered.append(i)
        valid_link.append(not is_crossed and not is_covered)

    # Union-find over passage vertices linked by valid segments.
    parent = list(range(len(pts)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for i, ok in enumerate(valid_link):
        if ok:
            union(i, i + 1)
    connected = find(0) == find(len(pts) - 1)

    endpoint_in_solid = point_in_solid(pts[0], outer, holes) or point_in_solid(
        pts[-1], outer, holes
    )

    reasons: list[str] = []
    if crossed:
        reasons.append(f"fence crosses passage segments {tuple(crossed)}")
    if covered:
        reasons.append(f"fence covers passage segments {tuple(covered)}")
    if endpoint_in_solid:
        reasons.append("a passage end lies inside the fenced solid")
    if not connected and not reasons:
        reasons.append("passage chain is disconnected")
    if connected and not reasons:
        reasons.append("passage preserved and both ends connected")

    return PassageReport(
        name=passage.name,
        connected=connected,
        segments_total=m,
        segments_public=sum(valid_link),
        crossed_by_fence=tuple(crossed),
        covered_segments=tuple(covered),
        endpoint_in_solid=endpoint_in_solid,
        reason="; ".join(reasons),
    )


def lattice_connected(
    start: Point,
    goal: Point,
    outer: Ring,
    holes: Sequence[Ring] = (),
    margin: int = 2,
) -> bool:
    """Exact unit-lattice reachability probe for two public points.

    The integer lattice in the bounding box of all geometry expanded by
    ``margin`` is searched with 4-neighbour moves.  A lattice node is blocked
    when it lies in the fenced solid; a unit adjacency edge is blocked when
    it intersects a boundary ring.  This is an independent verification
    instrument (used by tests), not part of the exhaustive objective.
    """
    all_x = [p[0] for p in outer] + [p[0] for h in holes for p in h] + [start[0], goal[0]]
    all_y = [p[1] for p in outer] + [p[1] for h in holes for p in h] + [start[1], goal[1]]
    x0, x1 = min(all_x) - margin, max(all_x) + margin
    y0, y1 = min(all_y) - margin, max(all_y) + margin
    barriers = [outer, *holes]

    def node_ok(p: Point) -> bool:
        if not (x0 <= p[0] <= x1 and y0 <= p[1] <= y1):
            return False
        return point_public(p, outer, holes) and not point_in_solid(p, outer, holes)

    def edge_ok(p: Point, q: Point) -> bool:
        for ring in barriers:
            n = len(ring)
            for i in range(n):
                c, d = ring[i], ring[(i + 1) % n]
                kind = segment_intersection_kind(p, q, c, d)
                if kind != NO_INTERSECTION:
                    return False
        return True

    if not node_ok(start) or not node_ok(goal):
        return False
    seen = {start}
    queue = deque([start])
    while queue:
        x, y = queue.popleft()
        if (x, y) == goal:
            return True
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            q = (x + dx, y + dy)
            if q in seen or not node_ok(q):
                continue
            if not edge_ok((x, y), q):
                continue
            seen.add(q)
            queue.append(q)
    return False
