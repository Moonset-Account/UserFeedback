"""Incremental event-time bucket corrections.

Reference semantics (``S23.py``): for a version ``(A, B, edges)`` the cumulative
pair count at edge ``e`` is

    C(e) = sum_i #{ j : b_j < a_i + e }          (strict on the B side, as
                                                  np.searchsorted(side="left") does)

and row ``k`` of the histogram is ``C(edges[k+1]) - C(edges[k])``, i.e. the number
of observation pairs whose lag falls in bin ``k``.  ``A`` and ``B`` are multisets of
values indexed by immutable observation IDs, so observations sharing a timestamp are
ordinary distinct members: ties are counted with full multiplicity, each ``(i, j)``
pair once.

The reference rebuilds ``C`` from scratch for each of the 97 versions, at
O(n log n) per version.  This module keeps ``C`` and one sorted mirror per side up to
date instead.  Revising a single observation on one side only perturbs the terms of
``C`` that involve *that* observation against the other, untouched side, so its exact
delta is two vectorised binary searches over that other side's sorted mirror:
O(|edges| log n) time and O(|edges|) temporary space per revision, for the whole run.

Why repeated corrections of the same ID come out right: the delta is always taken
between the value the ID holds *now* and the value it is being changed to.  Nothing
is cached per ID and no "original value" is remembered, so two corrections of one ID
compose exactly.  This is what protects the zero-lag bin and its neighbours, where a
pair ``(i, j)`` with ``a_i == b_j`` otherwise gets handed back to a bin it has
already left.
"""

from __future__ import annotations

import numpy as np

__all__ = ["histograms", "reference"]


def _mirror(values):
    """A sorted buffer holding one multiset plus one spare slot for re-insertion.

    Returns ``(buf, size)``; the live multiset is ``buf[:size]`` and ``buf[size]`` is
    free, so a revision can remove and re-insert one member without reallocating.
    """
    values = np.asarray(values, dtype=np.int64).reshape(-1)
    size = values.size
    buf = np.empty(size + 1, dtype=np.int64)
    buf[:size] = values
    buf[:size].sort()
    return buf, size


def _remove(buf, size, value):
    """Delete one occurrence of ``value`` from the sorted region ``buf[:size]``."""
    pos = int(np.searchsorted(buf[:size], value, side="left"))
    buf[pos:size - 1] = buf[pos + 1:size]
    return size - 1


def _insert(buf, size, value):
    """Insert ``value`` into the sorted region ``buf[:size]`` (one spare slot exists)."""
    pos = int(np.searchsorted(buf[:size], value, side="left"))
    buf[pos + 1:size + 1] = buf[pos:size]
    buf[pos] = value
    return size + 1


def histograms(a, b, edges, edits):
    """Exact lag histogram of the initial version and of every revision after it.

    ``a`` / ``b`` are observation values indexed by immutable observation ID, ``edges``
    is the bin-edge vector and ``edits`` is a sequence of ``(which, index, value)``
    revisions applied in order; ``which`` falsy selects side ``a``, truthy side ``b``,
    exactly as ``S23`` selects the side.  ``a`` / ``b`` are revised in place.

    Returns an ``int64`` array of shape ``(len(edits) + 1, len(edges) - 1)``: row ``0``
    is the initial version, row ``t`` the version after ``edits[t - 1]``.
    """
    edges = np.asarray(edges, dtype=np.int64).reshape(-1)
    a = np.asarray(a, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    if not a.flags.writeable:
        a = a.copy()
    if not b.flags.writeable:
        b = b.copy()

    buf_a, size_a = _mirror(a)               # sorted mirror of A's current multiset
    buf_b, size_b = _mirror(b)               # sorted mirror of B's current multiset

    cum = np.empty(edges.size, dtype=np.int64)
    for k in range(edges.size):
        cum[k] = np.searchsorted(buf_b[:size_b], a + edges[k], side="left").sum()

    rows = np.empty((len(edits) + 1, edges.size - 1), dtype=np.int64)
    rows[0] = np.diff(cum)

    for t, (which, index, value) in enumerate(edits):
        index = int(index)
        new = int(value)
        if which:
            old = int(b[index])
            # C(e) counts pairs (i, b_j) with b_j < a_i + e.  Replacing the one
            # observation b_index = old by new changes only its own n_a pair terms:
            #   -#{ i : old < a_i + e } + #{ i : new < a_i + e }
            #   = #{ i : a_i <= old - e } - #{ i : a_i <= new - e }
            cum += (np.searchsorted(buf_a[:size_a], old - edges, side="right")
                    - np.searchsorted(buf_a[:size_a], new - edges, side="right"))
            b[index] = new
            size_b = _remove(buf_b, size_b, old)
            size_b = _insert(buf_b, size_b, new)
        else:
            old = int(a[index])
            # The revised observation pairs against the current B multiset:
            #   #{ j : b_j < new + e } - #{ j : b_j < old + e }
            cum += (np.searchsorted(buf_b[:size_b], new + edges, side="left")
                    - np.searchsorted(buf_b[:size_b], old + edges, side="left"))
            a[index] = new
            size_a = _remove(buf_a, size_a, old)
            size_a = _insert(buf_a, size_a, new)
        rows[t + 1] = np.diff(cum)

    return rows


def reference(seed):
    """Drop-in replacement for :func:`S23.reference` built on the incremental path."""
    import S23

    a, b, edges, edits = S23.fixture(seed)
    return histograms(a, b, edges, edits)


if __name__ == "__main__":
    import sys

    print(reference(int(sys.argv[1]) if len(sys.argv) > 1 else 17))
