"""Segmented alignment of forensic audio marker tracks.

Two recorders each paused one or more times and may have run at slightly
different speeds.  Given time-ordered command markers on both tracks
(repeatable command labels, per-marker localisation error, known pause
breakpoints), this module aligns the two tracks segment by segment.

Model
-----
Pause breakpoints split each track into continuous segments; segment ``k`` of
track A is aligned with segment ``k`` of track B.  Inside one segment the
mapping between the two sample axes is an affine map

    b = slope * a + offset,        slope in [slope_lo, slope_hi]

Markers are matched strictly in order, only when their labels agree, and
every marker is used at most once.  A candidate set of matched pairs is
feasible only if some in-range ``(slope, offset)`` places every matched pair
within the combined localisation tolerance ``error_a + error_b``.

Objectives, in priority order:

1. maximise the number of matched markers;
2. minimise the maximum absolute residual over the matched pairs.

Every matching that is optimal under both criteria is reported, so equally
good alignments that place a repeated command at different positions are all
listed (``SegmentResult.solutions``).

Designed for small batches: at most ~12 markers per track per segment.
Only the Python standard library is used.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite
from typing import Sequence, Tuple

__all__ = [
    "Marker",
    "MatchedPair",
    "SegmentSolution",
    "SegmentResult",
    "AlignmentResult",
    "align_segment",
    "align_tracks",
]

_EPS = 1e-9
_RTOL = 1e-7


# ---------------------------------------------------------------------------
# Public data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Marker:
    """One command marker on a recorder track.

    ``pos``   sample position (must be non-decreasing along a track);
    ``label`` command category, may repeat within a track;
    ``error`` localisation error of the position, in samples (>= 0).
    """

    pos: float
    label: str
    error: float = 0.0


@dataclass(frozen=True)
class MatchedPair:
    """One matched marker pair, indices are local to their segment."""

    a_index: int
    b_index: int
    label: str
    a_pos: float
    b_pos: float
    residual: float  # b_pos - (slope * a_pos + offset)


@dataclass(frozen=True)
class SegmentSolution:
    """One optimal alignment of a segment.

    ``slope`` / ``offset``  best-fit affine map for this matching;
    ``max_residual``        largest absolute residual over ``pairs``;
    ``pairs``               matched pairs in track order;
    ``unmatched_a`` / ``unmatched_b``  segment-local indices not matched.
    """

    slope: float
    offset: float
    max_residual: float
    pairs: Tuple[MatchedPair, ...]
    unmatched_a: Tuple[int, ...]
    unmatched_b: Tuple[int, ...]


@dataclass(frozen=True)
class SegmentResult:
    """Alignment outcome for one segment pair.

    ``solutions`` holds *all* equally optimal alignments (same match count
    and same minimal max residual).  ``truncated`` is True when the search
    hit the ``max_solutions`` cap, in which case the list may be incomplete.
    """

    segment_index: int
    markers_a: Tuple[Marker, ...]
    markers_b: Tuple[Marker, ...]
    solutions: Tuple[SegmentSolution, ...]
    truncated: bool = False

    @property
    def primary(self) -> SegmentSolution:
        """Deterministically chosen representative (lexicographically first)."""
        return self.solutions[0]

    @property
    def is_ambiguous(self) -> bool:
        """True when several equally optimal correspondences exist."""
        return len(self.solutions) > 1

    @property
    def match_count(self) -> int:
        return len(self.primary.pairs)


@dataclass(frozen=True)
class AlignmentResult:
    """Whole-track alignment: one :class:`SegmentResult` per segment."""

    segments: Tuple[SegmentResult, ...]

    @property
    def total_matches(self) -> int:
        return sum(seg.match_count for seg in self.segments)

    @property
    def is_ambiguous(self) -> bool:
        return any(seg.is_ambiguous for seg in self.segments)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _validate_markers(markers: Sequence[Marker], name: str) -> list:
    ms = list(markers)
    prev = None
    for mk in ms:
        if not isinstance(mk, Marker):
            raise TypeError(f"{name} entries must be Marker instances, got {type(mk)!r}")
        if not isfinite(mk.pos):
            raise ValueError(f"{name}: non-finite position {mk.pos!r}")
        if not isinstance(mk.label, str) or not mk.label:
            raise ValueError(f"{name}: label must be a non-empty string")
        if not isfinite(mk.error) or mk.error < 0:
            raise ValueError(f"{name}: error must be a finite value >= 0")
        if prev is not None and mk.pos < prev:
            raise ValueError(f"{name}: positions must be non-decreasing")
        prev = mk.pos
    return ms


def _validate_pauses(pauses: Sequence[float], name: str) -> list:
    ps = [float(p) for p in pauses]
    for p in ps:
        if not isfinite(p):
            raise ValueError(f"{name}: non-finite breakpoint {p!r}")
    for k in range(1, len(ps)):
        if ps[k] <= ps[k - 1]:
            raise ValueError(f"{name}: breakpoints must be strictly increasing")
    return ps


def _validate_slope_range(slope_range) -> Tuple[float, float]:
    try:
        lo, hi = slope_range
    except (TypeError, ValueError):
        raise ValueError("slope_range must be a (lo, hi) pair") from None
    lo, hi = float(lo), float(hi)
    if not (isfinite(lo) and isfinite(hi)) or not 0.0 < lo <= hi:
        raise ValueError("slope_range must satisfy 0 < lo <= hi")
    return lo, hi


# ---------------------------------------------------------------------------
# Geometry: feasibility gate and best fit for a fixed set of pairs
# ---------------------------------------------------------------------------

def _slope_interval(points, slope_lo, slope_hi):
    """Slope interval in which all pairs can meet their tolerances.

    ``points`` is a list of ``(a_pos, b_pos, tol)``.  For a fixed slope ``s``
    an offset exists iff ``max(b - tol - s*a) <= min(b + tol - s*a)``; each
    pairwise comparison is linear in ``s``, so the feasible slopes form an
    interval.  Returns ``(lo, hi)`` or ``None`` when empty.
    """
    lo, hi = slope_lo, slope_hi
    for a_i, b_i, t_i in points:
        for a_j, b_j, t_j in points:
            # b_i - t_i - s*a_i <= b_j + t_j - s*a_j
            d = a_j - a_i
            rhs = (b_j - b_i) + t_i + t_j
            if d > _EPS:
                hi = min(hi, rhs / d)
            elif d < -_EPS:
                lo = max(lo, rhs / d)
            elif rhs < -_EPS:
                return None
    slack = _RTOL * max(1.0, abs(lo), abs(hi))
    if lo > hi + slack:
        return None
    if lo > hi:  # numerical slack: collapse to a point inside the given range
        mid = min(max((lo + hi) / 2.0, slope_lo), slope_hi)
        lo = hi = mid
    return lo, hi


def _best_fit(points, lo, hi):
    """Slope/offset minimising the max absolute residual over ``points``.

    For fixed ``s`` the best offset is the midpoint of the value range, so
    ``r(s) = (max(b - s*a) - min(b - s*a)) / 2`` is convex piecewise linear;
    its minimum on ``[lo, hi]`` is attained at an endpoint or at a crossing
    of two lines ``b_p - s*a_p = b_q - s*a_q``.  Ties are broken towards the
    slope closest to 1.0 (recorders run at nearly equal speeds).
    Returns ``(slope, offset, max_residual)``.
    """
    if not points:
        return min(max(1.0, lo), hi), 0.0, 0.0
    cands = {lo, hi}
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            da = points[i][0] - points[j][0]
            if abs(da) > _EPS:
                s = (points[i][1] - points[j][1]) / da
                if lo - _EPS <= s <= hi + _EPS:
                    cands.add(min(max(s, lo), hi))
    best_r = None
    best_slopes = []
    for s in sorted(cands):
        vals = [b - s * a for a, b, _ in points]
        r = (max(vals) - min(vals)) / 2.0
        if best_r is None or r < best_r - _RTOL * max(1.0, best_r):
            best_r = r
            best_slopes = [s]
        elif r <= best_r + _RTOL * max(1.0, best_r):
            best_slopes.append(s)
    s = min(best_slopes, key=lambda x: (abs(x - 1.0), x))
    vals = [b - s * a for a, b, _ in points]
    t = (max(vals) + min(vals)) / 2.0
    r = max(abs(v - t) for v in vals)
    return s, t, r


# ---------------------------------------------------------------------------
# Matching search (order-preserving, label-constrained, feasibility-pruned)
# ---------------------------------------------------------------------------

class _Truncated(Exception):
    pass


def _points(a, b, chosen):
    return [(a[i].pos, b[j].pos, a[i].error + b[j].error) for i, j in chosen]


def _search(a, b, slope_lo, slope_hi, max_solutions):
    """Return ``(solutions, truncated)`` for one segment pair."""
    n, m = len(a), len(b)

    # Upper bound on matches obtainable from suffixes (ignores geometry),
    # used only for branch pruning.
    ub = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best = ub[i + 1][j]
            if ub[i][j + 1] > best:
                best = ub[i][j + 1]
            if a[i].label == b[j].label and ub[i + 1][j + 1] + 1 > best:
                best = ub[i + 1][j + 1] + 1
            ub[i][j] = best

    # Phase 1: largest feasible match count.
    best_count = 0

    def dfs_count(i, j, chosen):
        nonlocal best_count
        c = len(chosen)
        if c > best_count:
            best_count = c
        if c + ub[i][j] <= best_count:
            return
        for ii in range(i, n):
            if c + ub[ii][j] <= best_count:
                break
            for jj in range(j, m):
                if a[ii].label != b[jj].label:
                    continue
                if c + 1 + ub[ii + 1][jj + 1] <= best_count:
                    continue
                chosen2 = chosen + ((ii, jj),)
                if _slope_interval(_points(a, b, chosen2), slope_lo, slope_hi) is None:
                    continue
                dfs_count(ii + 1, jj + 1, chosen2)

    dfs_count(0, 0, ())

    # Phase 2: enumerate every feasible matching of size ``best_count`` and
    # keep those whose minimal max residual ties for the global minimum.
    raw = []  # (chosen, slope, offset, max_residual)
    best_r = None
    truncated = False

    def record(chosen):
        nonlocal best_r, truncated
        if len(raw) >= max_solutions:
            truncated = True
            raise _Truncated
        pts = _points(a, b, chosen)
        iv = _slope_interval(pts, slope_lo, slope_hi)
        s, t, r = _best_fit(pts, iv[0], iv[1])
        raw.append((chosen, s, t, r))
        if best_r is None or r < best_r:
            best_r = r

    def dfs_all(i, j, chosen):
        c = len(chosen)
        if c == best_count:
            record(chosen)
            return
        if c + ub[i][j] < best_count:
            return
        for ii in range(i, n):
            if c + ub[ii][j] < best_count:
                break
            for jj in range(j, m):
                if a[ii].label != b[jj].label:
                    continue
                if c + 1 + ub[ii + 1][jj + 1] < best_count:
                    continue
                chosen2 = chosen + ((ii, jj),)
                if _slope_interval(_points(a, b, chosen2), slope_lo, slope_hi) is None:
                    continue
                dfs_all(ii + 1, jj + 1, chosen2)

    try:
        dfs_all(0, 0, ())
    except _Truncated:
        pass

    tol = _RTOL * max(1.0, best_r)
    kept = [entry for entry in raw if entry[3] <= best_r + tol]
    kept.sort(key=lambda e: e[0])  # deterministic order
    solutions = tuple(
        _build_solution(a, b, chosen, s, t, r) for chosen, s, t, r in kept
    )
    return solutions, truncated


def _build_solution(a, b, chosen, slope, offset, max_residual):
    pairs = []
    used_a, used_b = set(), set()
    for i, j in chosen:
        residual = b[j].pos - (slope * a[i].pos + offset)
        pairs.append(MatchedPair(i, j, a[i].label, a[i].pos, b[j].pos, residual))
        used_a.add(i)
        used_b.add(j)
    return SegmentSolution(
        slope=slope,
        offset=offset,
        max_residual=max_residual,
        pairs=tuple(pairs),
        unmatched_a=tuple(i for i in range(len(a)) if i not in used_a),
        unmatched_b=tuple(j for j in range(len(b)) if j not in used_b),
    )


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def align_segment(
    markers_a: Sequence[Marker],
    markers_b: Sequence[Marker],
    slope_range,
    *,
    max_solutions: int = 512,
    segment_index: int = 0,
) -> SegmentResult:
    """Align one continuous segment of track A with one of track B.

    ``slope_range`` is a ``(lo, hi)`` pair with ``0 < lo <= hi``.
    ``max_solutions`` caps the enumeration of equally optimal alignments.
    """
    a = _validate_markers(markers_a, "markers_a")
    b = _validate_markers(markers_b, "markers_b")
    lo, hi = _validate_slope_range(slope_range)
    if not isinstance(max_solutions, int) or max_solutions < 1:
        raise ValueError("max_solutions must be a positive integer")
    solutions, truncated = _search(a, b, lo, hi, max_solutions)
    return SegmentResult(segment_index, tuple(a), tuple(b), solutions, truncated)


def _split_segments(markers, pauses):
    """Group markers by pause breakpoints.

    A marker belongs to the segment after every pause breakpoint ``p`` with
    ``p <= marker.pos`` (a marker exactly at a breakpoint counts as recorded
    after the pause).
    """
    segs = [[] for _ in range(len(pauses) + 1)]
    for mk in markers:
        segs[bisect_right(pauses, mk.pos)].append(mk)
    return segs


def align_tracks(
    markers_a: Sequence[Marker],
    pauses_a: Sequence[float],
    markers_b: Sequence[Marker],
    pauses_b: Sequence[float],
    slope_range,
    *,
    max_solutions: int = 512,
) -> AlignmentResult:
    """Align two full tracks using their known pause breakpoints.

    Segment ``k`` of track A is paired with segment ``k`` of track B, so both
    tracks must yield the same number of segments (``len(pauses) + 1``);
    otherwise :class:`ValueError` is raised.
    """
    a = _validate_markers(markers_a, "markers_a")
    b = _validate_markers(markers_b, "markers_b")
    pa = _validate_pauses(pauses_a, "pauses_a")
    pb = _validate_pauses(pauses_b, "pauses_b")
    lo, hi = _validate_slope_range(slope_range)
    if not isinstance(max_solutions, int) or max_solutions < 1:
        raise ValueError("max_solutions must be a positive integer")
    segs_a = _split_segments(a, pa)
    segs_b = _split_segments(b, pb)
    if len(segs_a) != len(segs_b):
        raise ValueError(
            "pause breakpoints imply different segment counts "
            f"({len(segs_a)} vs {len(segs_b)}); segment pairing is ambiguous"
        )
    results = []
    for k, (sa, sb) in enumerate(zip(segs_a, segs_b)):
        solutions, truncated = _search(sa, sb, lo, hi, max_solutions)
        results.append(
            SegmentResult(k, tuple(sa), tuple(sb), solutions, truncated)
        )
    return AlignmentResult(tuple(results))
