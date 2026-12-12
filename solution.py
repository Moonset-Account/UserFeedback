"""Median of all pairwise slopes between observations at distinct times.

Given samples (t_i, y_i), consider every unordered pair (i, j) with t_i != t_j
and the slope (y_i - y_j) / (t_i - t_j).  Observations sharing a time are
never paired with each other, but each such observation is paired separately
with every observation at every other distinct time.  The returned value is
the median of the resulting slopes (mean of the two central values when the
number of slopes is even), matching ``statistics.median`` semantics.

Design constraints
------------------
* Relative error <= 1e-11 even when a common offset pushes readings into the
  high integers of double precision (up to 2**52 and beyond).  All time /
  reading arithmetic is therefore done in exact 64-bit integers and only the
  final per-pair division is performed in IEEE-754 float64.
* Peak temporary allocation <= 10 MiB.  The slopes are stored in one compact
  preallocated ``numpy.float64`` buffer (for n = 1350 this is about 7 MiB),
  pairs are evaluated in small chunks whose scratch space is O(n), and the
  median is obtained with an in-place sort instead of a copy-making routine
  such as ``numpy.median``.
"""

from __future__ import annotations

import numpy as np

__all__ = ["median_pairwise_slope", "solve"]


def _as_int64(values, name):
    """Coerce *values* to a 1-D ``int64`` array without silent truncation.

    Floating point inputs are accepted as long as they hold integral values,
    mirroring the reference which casts every datum through ``int(...)``.
    """
    arr = np.asarray(values)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional, got shape {arr.shape}")
    if arr.dtype.kind in ("i", "u"):
        if arr.dtype != np.int64:
            arr = arr.astype(np.int64)
        return arr
    if arr.dtype.kind == "f":
        rounded = np.rint(arr)
        if not np.all(rounded == arr):
            raise ValueError(f"{name} contains non-integral floating point values")
        return rounded.astype(np.int64)
    # Fallback for object arrays / lists of Python ints.
    return np.asarray([int(v) for v in arr.tolist()], dtype=np.int64)


def median_pairwise_slope(times, readings) -> float:
    """Return the median slope over all pairs with distinct times."""
    t = _as_int64(times, "times")
    y = _as_int64(readings, "readings")
    if t.shape != y.shape:
        raise ValueError("times and readings must have the same length")
    n = t.shape[0]
    if n < 2:
        raise ValueError("at least two observations are required")

    # Exact count of valid pairs (t_i != t_j), so the single output buffer is
    # allocated once at its exact final size and never resized.
    pair_count = 0
    for i in range(n):
        pair_count += int(np.count_nonzero(t[:i] != t[i]))
    if pair_count == 0:
        raise ValueError("no pair of observations has distinct times")

    slopes = np.empty(pair_count, dtype=np.float64)
    write = 0
    for i in range(1, n):
        prior = slice(0, i)
        mask = t[prior] != t[i]
        if not mask.any():
            continue
        # Integer subtraction is exact regardless of any large common offset;
        # only the correctly-rounded division happens in floating point.
        dt = (t[i] - t[prior])[mask].astype(np.float64)
        dy = (y[i] - y[prior])[mask].astype(np.float64)
        m = dt.shape[0]
        slopes[write:write + m] = dy / dt
        write += m

    # In-place ordering: np.sort / np.median would allocate a second full
    # array, roughly doubling the tracked temporary peak.
    slopes.sort()
    mid = pair_count // 2
    if pair_count & 1:
        return float(slopes[mid])
    return float((slopes[mid - 1] + slopes[mid]) * 0.5)


# Concise alias expected by some harnesses.
solve = median_pairwise_slope
