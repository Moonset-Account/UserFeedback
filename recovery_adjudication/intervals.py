"""Half-open interval helpers used for freeze coverage windows.

All time intervals use the half-open convention ``[start, end)``: an identity
is frozen at ``start`` and remains frozen up to but not including ``end``.
Two receipts touching at a boundary therefore do not share any instant.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence


def normalize(start: Any, end: Any) -> Optional[tuple]:
    """Return ``(start, end)`` for a valid non-empty interval, else ``None``."""
    if start is None or end is None:
        return None
    if end <= start:
        return None
    return (start, end)


def merge(intervals: Sequence[tuple]) -> list[tuple]:
    """Merge overlapping half-open intervals into disjoint sorted intervals.

    Adjacent half-open intervals ``[a, b)`` and ``[b, c)`` are not merged,
    because they share no frozen instant; merging them would falsely claim
    coverage at the boundary instant.
    """
    ordered = sorted(iv for iv in intervals if iv is not None)
    merged: list[tuple] = []
    for start, end in ordered:
        if merged and start < merged[-1][1]:
            prev_start, prev_end = merged[-1]
            if end > prev_end:
                merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))
    return merged


def _intersect_two(a: Sequence[tuple], b: Sequence[tuple]) -> list[tuple]:
    """Intersect two sorted lists of disjoint half-open intervals."""
    i = j = 0
    out: list[tuple] = []
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if lo < hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        elif b[j][1] < a[i][1]:
            j += 1
        else:
            i += 1
            j += 1
    return out


def intersection(intervals: Sequence[Sequence[tuple]]) -> list[tuple]:
    """Intersect coverage unions, one interval list per identity.

    Returns the sorted disjoint intervals covered simultaneously by every
    identity; an empty list means no common frozen instant exists.
    """
    sets = [list(ivs) for ivs in intervals]
    if not sets or any(not ivs for ivs in sets):
        return []
    common = sets[0]
    for nxt in sets[1:]:
        common = _intersect_two(common, nxt)
        if not common:
            return []
    return common


def earliest_covered_instant(
    windows: Sequence[tuple], not_before: Any, as_of: Any
) -> Optional[Any]:
    """Earliest common-coverage instant >= ``not_before`` and <= ``as_of``.

    Walks the (possibly multi-segment) common windows so that an instant
    falling in a coverage gap is advanced to the next covered segment.
    Returns ``None`` when no such instant exists within ``as_of``.
    """
    for start, end in windows:
        candidate = max(start, not_before)
        if candidate >= end:
            continue
        if candidate > as_of:
            return None
        return candidate
    return None
