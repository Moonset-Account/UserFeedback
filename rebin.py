"""Exact rebinning of clock readings into fixed integer bins.

Semantics (identical to the reference bisect implementation):

* a reading strictly below an edge stays in the left bin;
* a reading equal to an interior edge enters the right bin
  (``bisect_right`` semantics);
* the rightmost edge itself enters the final bin;
* readings outside ``[edges[0], edges[-1]]`` are not counted.

All counts are exact 64-bit integers.  When the edges and readings
live in a single floating-point binade (the common large-offset clock
case) the bin index is computed with exact integer ULP arithmetic;
otherwise a fully general ``numpy.searchsorted`` path is used.
"""

from __future__ import annotations

import numpy as np

__all__ = ["rebin"]


def rebin(values, edges):
    """Return exact per-bin counts of *values* over *edges*.

    Parameters
    ----------
    values : array_like of float
        Clock readings.
    edges : array_like of float
        Monotonic bin edges, ``len(edges) - 1`` bins are produced.

    Returns
    -------
    numpy.ndarray of numpy.int64
        Integer counts, shape ``(len(edges) - 1,)``.
    """
    values = np.ascontiguousarray(values, dtype=np.float64)
    edges = np.ascontiguousarray(edges, dtype=np.float64)
    if edges.ndim != 1 or edges.size < 2:
        raise ValueError("edges must be a 1-D array with at least two entries")
    if np.any(np.diff(edges) <= 0):
        raise ValueError("edges must be strictly increasing")
    if values.ndim != 1:
        raise ValueError("values must be a 1-D array")

    n = int(edges.size) - 1

    fast = _ulp_path(values, edges, n)
    if fast is not None:
        return fast
    return _searchsorted_path(values, edges, n)


def _searchsorted_path(values, edges, n):
    # bisect_right: an interior edge value enters the right bin.
    idx = np.searchsorted(edges, values, side="right") - 1
    # The rightmost endpoint itself belongs to the final bin.
    idx = np.where(values == edges[-1], n - 1, idx)
    valid = (idx >= 0) & (idx < n)
    counts = np.bincount(idx[valid], minlength=n)[:n]
    return np.ascontiguousarray(counts, dtype=np.int64)


def _ulp_path(values, edges, n):
    """Exact integer-ULP path, or ``None`` when its preconditions fail."""
    lo = edges[0]
    hi = edges[-1]
    if not np.isfinite(lo) or lo <= 0.0 or not np.isfinite(hi):
        return None
    # Integer bit differences are linear in ULP index only inside one
    # binade, i.e. [lo, 2*lo).
    if hi >= 2.0 * lo:
        return None
    if values.size and (not np.all(np.isfinite(values))
                        or np.max(np.abs(values)) >= 2.0 * lo):
        return None

    base = np.int64(np.float64(lo).view(np.int64))
    edge_idx = edges.view(np.int64) - base
    gaps = np.diff(edge_idx)
    step = gaps[0]
    # Require uniform ULP spacing; otherwise defer to the generic path.
    if step <= 0 or not np.all(gaps == step):
        return None

    value_idx = values.view(np.int64) - base
    bin_idx = value_idx // step
    # Rightmost endpoint lands in the final bin, mirroring the reference.
    bin_idx = np.where(value_idx == edge_idx[-1], n - 1, bin_idx)
    # Readings outside the covered range are discarded.
    valid = (value_idx >= 0) & (value_idx <= edge_idx[-1])
    counts = np.bincount(bin_idx[valid], minlength=n)[:n]
    return np.ascontiguousarray(counts, dtype=np.int64)
