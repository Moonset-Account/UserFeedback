"""Integer half-open interval-set arithmetic.

All intervals are ``[start, end)`` with integer endpoints.  Interval sets are
represented as lists of disjoint, non-empty intervals sorted by ``start``.
"""

from __future__ import annotations

from typing import List, Sequence, Tuple

Interval = Tuple[int, int]
IntervalSet = List[Interval]


def merge_intervals(intervals: Sequence[Interval]) -> IntervalSet:
    """Merge overlapping or touching intervals; drop empty ones.

    ``[1, 3)`` and ``[3, 5)`` are merged because they share no uncovered
    integer time point (the union covers 1..4 continuously).
    """
    valid = sorted((s, e) for s, e in intervals if e > s)
    merged: IntervalSet = []
    for start, end in valid:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def intersect_interval_sets(a: Sequence[Interval], b: Sequence[Interval]) -> IntervalSet:
    """Intersection of two interval sets."""
    i = j = 0
    out: IntervalSet = []
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if hi > lo:
            out.append((lo, hi))
        if a[i][1] <= b[j][1]:
            i += 1
        else:
            j += 1
    return out


def subtract_interval_sets(base: Sequence[Interval], cut: Sequence[Interval]) -> IntervalSet:
    """Return ``base`` with every part covered by ``cut`` removed."""
    out: IntervalSet = []
    for b_start, b_end in base:
        cursor = b_start
        for c_start, c_end in cut:
            if c_end <= cursor:
                continue
            if c_start >= b_end:
                break
            if c_start > cursor:
                out.append((cursor, min(c_start, b_end)))
            cursor = max(cursor, c_end)
            if cursor >= b_end:
                break
        if cursor < b_end:
            out.append((cursor, b_end))
    return merge_intervals(out)


def intervals_length(intervals: Sequence[Interval]) -> int:
    """Total number of covered integer time units."""
    return sum(e - s for s, e in intervals)
