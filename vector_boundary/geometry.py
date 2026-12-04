"""Exact integer-coordinate geometry primitives for the vector boundary library.

All predicates in this module are exact: coordinates are integers and any
intermediate comparison uses ``fractions.Fraction`` when a rational point is
needed.  No floating-point arithmetic is used for geometric decisions.

The library intentionally works with plain ``(x, y)`` tuples so that callers
can pass any sequence of integer pairs.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Sequence

Point = tuple[int, int]
AnyPoint = tuple[object, object]

# Intersection classification codes.
NO_INTERSECTION = "none"
PROPER_CROSS = "proper"          # interiors of both segments cross
ENDPOINT_TOUCH = "endpoint"      # contact involving at least one segment end
COLLINEAR_OVERLAP = "collinear"  # collinear segments share more than a point


def as_point(p: Sequence[object]) -> tuple[object, object]:
    """Normalise a sequence-like point into a 2-tuple."""
    return (p[0], p[1])


def cross(a: Sequence[object], b: Sequence[object], c: Sequence[object]) -> object:
    """Twice the signed area of triangle ``a, b, c`` (exact)."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def dot(a: Sequence[object], b: Sequence[object]) -> object:
    return a[0] * b[0] + a[1] * b[1]


def on_segment(a: Sequence[object], b: Sequence[object], p: Sequence[object]) -> bool:
    """Return True iff ``p`` lies on the closed segment ``ab``.

    The caller is expected to have already verified collinearity, but the
    cross check is repeated here so the function is safe standalone.
    """
    if cross(a, b, p) != 0:
        return False
    return (
        min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
        and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])
    )


def segment_intersection_kind(
    a: Sequence[object],
    b: Sequence[object],
    c: Sequence[object],
    d: Sequence[object],
) -> str:
    """Classify the relationship of closed segments ``ab`` and ``cd``.

    Returns one of the module-level ``*`` constants.  The classification is
    exact for integer and rational coordinates.
    """
    cr1 = cross(a, b, c)
    cr2 = cross(a, b, d)
    cr3 = cross(c, d, a)
    cr4 = cross(c, d, b)

    if cr1 == 0 and cr2 == 0 and cr3 == 0 and cr4 == 0:
        # All four points collinear: measure the overlap on one axis.
        if a[0] != b[0]:
            ab_lo, ab_hi = sorted((a[0], b[0]))
            cd_lo, cd_hi = sorted((c[0], d[0]))
        else:
            ab_lo, ab_hi = sorted((a[1], b[1]))
            cd_lo, cd_hi = sorted((c[1], d[1]))
        overlap_lo = max(ab_lo, cd_lo)
        overlap_hi = min(ab_hi, cd_hi)
        if overlap_lo > overlap_hi:
            return NO_INTERSECTION
        if overlap_lo == overlap_hi:
            return ENDPOINT_TOUCH
        return COLLINEAR_OVERLAP

    ab_crosses_cd = (cr1 > 0 and cr2 < 0) or (cr1 < 0 and cr2 > 0)
    cd_crosses_ab = (cr3 > 0 and cr4 < 0) or (cr3 < 0 and cr4 > 0)
    if ab_crosses_cd and cd_crosses_ab:
        return PROPER_CROSS

    # Any remaining contact is at an endpoint / T-junction / vertex touch.
    if (
        on_segment(a, b, c)
        or on_segment(a, b, d)
        or on_segment(c, d, a)
        or on_segment(c, d, b)
    ):
        return ENDPOINT_TOUCH
    return NO_INTERSECTION


def segments_intersect(
    a: Sequence[object],
    b: Sequence[object],
    c: Sequence[object],
    d: Sequence[object],
) -> bool:
    return segment_intersection_kind(a, b, c, d) != NO_INTERSECTION


def intersection_parameter(
    a: Sequence[object], b: Sequence[object], c: Sequence[object], d: Sequence[object]
) -> Fraction | None:
    """Parameter ``t`` with ``ab(t) = a + t*(b-a)`` at the crossing.

    Only defined for a single (proper or endpoint) intersection; returns
    ``None`` for parallel/collinear cases.
    """
    den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
    if den == 0:
        return None
    num = (c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])
    return Fraction(num, den)


def shoelace2(ring: Sequence[Sequence[object]]) -> int:
    """Signed doubled area via the shoelace formula (exact integer)."""
    total = 0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - y1 * x2
    return total


def signed_area2(ring: Sequence[Point]) -> int:
    return shoelace2(ring)


def abs_area2(ring: Sequence[Point]) -> int:
    """Absolute doubled area (always a non-negative integer)."""
    return abs(shoelace2(ring))


def is_ccw(ring: Sequence[Point]) -> bool:
    return shoelace2(ring) > 0


def point_in_ring(
    p: Sequence[object], ring: Sequence[Sequence[object]]
) -> str:
    """Classify ``p`` against a closed simple ring.

    Returns ``"inside"``, ``"outside"`` or ``"boundary"``.  Works for
    integer and rational points and does not depend on ring orientation.
    """
    n = len(ring)
    if n < 3:
        return "outside"
    for i in range(n):
        a = ring[i]
        b = ring[(i + 1) % n]
        if cross(a, b, p) == 0 and on_segment(a, b, p):
            return "boundary"

    inside = False
    px, py = p[0], p[1]
    for i in range(n):
        ax, ay = ring[i]
        bx, by = ring[(i + 1) % n]
        # Standard exact ray cast to +x; the strict y comparisons handle
        # vertices consistently (a vertex is counted by exactly one side).
        if (ay > py) != (by > py):
            # x coordinate of the edge at height py, compared exactly as
            # px < ax + (bx-ax)*(py-ay)/(by-ay).
            # Multiply through by the (signed) denominator to stay exact.
            dy = by - ay
            lhs = (px - ax) * dy
            rhs = (bx - ax) * (py - ay)
            if dy > 0:
                if lhs < rhs:
                    inside = not inside
            else:
                if lhs > rhs:
                    inside = not inside
    return "inside" if inside else "outside"


def point_inside_or_on(p: Sequence[object], ring: Sequence[Sequence[object]]) -> bool:
    return point_in_ring(p, ring) in ("inside", "boundary")


def is_simple_ring(ring: Sequence[Point]) -> bool:
    """True iff ``ring`` is a closed simple polygon (no self-intersection).

    Consecutive collinear edges and 180-degree vertices are allowed.
    """
    n = len(ring)
    if n < 3:
        return False
    if len({(int(x), int(y)) for x, y in ring}) != n:
        return False
    for i in range(n):
        a = ring[i]
        b = ring[(i + 1) % n]
        for j in range(i + 1, n):
            # Edge j starts at ring[j]; skip the edge sharing endpoint b.
            if j == i + 1:
                continue
            if i == 0 and j == n - 1:
                # Last edge (v[n-1] -> v[0]) is adjacent to edge 0.
                continue
            c = ring[j]
            d = ring[(j + 1) % n]
            if segment_intersection_kind(a, b, c, d) != NO_INTERSECTION:
                return False
    return True


def rings_properly_cross(r1: Sequence[Point], r2: Sequence[Point]) -> bool:
    """True if any edge pair of the two rings crosses in both interiors."""
    n, m = len(r1), len(r2)
    for i in range(n):
        a, b = r1[i], r1[(i + 1) % n]
        for j in range(m):
            c, d = r2[j], r2[(j + 1) % m]
            if segment_intersection_kind(a, b, c, d) == PROPER_CROSS:
                return True
    return False


def polygon_contains_polygon(
    container: Sequence[Point], contained: Sequence[Point]
) -> bool:
    """Exact containment test: is the closed region of ``contained`` inside
    the closed region of ``container``?

    Both rings must be simple.  Boundary contact (shared vertices, collinear
    overlap) is allowed.  The decision is made by (1) every vertex of the
    contained ring lying in/on the container, (2) no proper edge crossings,
    and (3) one strictly-interior witness point of the contained ring lying
    in/on the container.
    """
    if not container or not contained:
        return False
    for q in contained:
        if not point_inside_or_on(q, container):
            return False
    if rings_properly_cross(container, contained):
        return False
    witness = interior_witness(contained)
    if witness is None:
        # Degenerate ring: vertex/edge checks already imply containment of
        # the degenerate chain.
        return True
    return point_inside_or_on(witness, container)


def interior_witness(ring: Sequence[Point]) -> Fraction | tuple[Fraction, Fraction] | None:
    """Return a point guaranteed (locally) inside a simple integer ring.

    We nudge the midpoint of every edge a tiny rational step along the
    interior normal (orientation is derived from signed area) and return the
    first nudged point that ray-casts as ``inside`` the ring.  The nudge is
    proportional to the edge length, so it is arbitrarily small relative to
    the edge.  The result is exact (``Fraction``).
    """
    n = len(ring)
    if n < 3 or shoelace2(ring) == 0:
        return None
    ccw = shoelace2(ring) > 0
    for i in range(n):
        ax, ay = ring[i]
        bx, by = ring[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if length2 == 0:
            continue
        mx = Fraction(ax + bx, 2)
        my = Fraction(ay + by, 2)
        # Left normal of directed edge is (-dy, dx); for CCW rings the
        # interior is on the left.  Nudge by 1/100000 of the edge length.
        nx, ny = -dy, dx
        scale = Fraction(1, 100_000)
        px = mx + Fraction(nx) * scale
        py = my + Fraction(ny) * scale
        if point_in_ring((px, py), ring) == "inside":
            return (px, py)
        # Try the opposite normal in case orientation detection was off.
        px2 = mx - Fraction(nx) * scale
        py2 = my - Fraction(ny) * scale
        if point_in_ring((px2, py2), ring) == "inside":
            return (px2, py2)
    return None


def segment_boundary_intersections(
    seg_a: Sequence[object], seg_b: Sequence[object], ring: Sequence[Point]
) -> list[Fraction]:
    """Parameters t in [0,1] where segment ``ab`` meets ``ring`` boundary."""
    ts: list[Fraction] = []
    n = len(ring)
    for i in range(n):
        c, d = ring[i], ring[(i + 1) % n]
        kind = segment_intersection_kind(seg_a, seg_b, c, d)
        if kind == NO_INTERSECTION:
            continue
        t = intersection_parameter(seg_a, seg_b, c, d)
        if t is not None:
            ts.append(t)
        elif kind == COLLINEAR_OVERLAP:
            # Add the parameters of the overlap endpoints on ab.
            for p in (c, d):
                if on_segment(seg_a, seg_b, p):
                    ts.append(_parameter_on_segment(seg_a, seg_b, p))
            for p in (seg_a, seg_b):
                if on_segment(c, d, p):
                    ts.append(_parameter_on_segment(seg_a, seg_b, p))
        else:  # ENDPOINT_TOUCH with parallel-ish degeneracy
            for p in (c, d, seg_a, seg_b):
                if on_segment(seg_a, seg_b, p):
                    ts.append(_parameter_on_segment(seg_a, seg_b, p))
    ts.append(Fraction(0))
    ts.append(Fraction(1))
    # Deduplicate exactly while sorting.
    return sorted(set(ts))


def _parameter_on_segment(
    a: Sequence[object], b: Sequence[object], p: Sequence[object]
) -> Fraction:
    if a[0] != b[0]:
        return Fraction(p[0] - a[0], b[0] - a[0])
    return Fraction(p[1] - a[1], b[1] - a[1])


def segment_has_interior_in_ring(
    seg_a: Sequence[object], seg_b: Sequence[object], ring: Sequence[Point]
) -> bool:
    """True if any open sub-interval of ``ab`` lies strictly inside ``ring``."""
    ts = segment_boundary_intersections(seg_a, seg_b, ring)
    for t0, t1 in zip(ts, ts[1:]):
        if t1 <= t0:
            continue
        tm = (t0 + t1) / 2
        pm = (
            seg_a[0] + tm * (seg_b[0] - seg_a[0]),
            seg_a[1] + tm * (seg_b[1] - seg_a[1]),
        )
        if point_in_ring(pm, ring) == "inside":
            return True
    return False


def bbox(points: Iterable[Sequence[object]]) -> tuple[int, int, int, int]:
    pts = list(points)
    xs = [int(p[0]) for p in pts]
    ys = [int(p[1]) for p in pts]
    return min(xs), min(ys), max(xs), max(ys)
