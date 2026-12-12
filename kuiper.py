"""Fast, exact two-sample Kuiper statistic for integer-valued readings.

The reference definition (see ``S09.py``) evaluates, at every distinct
observed value ``v``,

    D(v) = mean(x <= v) - mean(y <= v)

and returns ``max(D) - min(D)`` with both extrema clamped at zero.  Evaluating
that literally costs one full pass over each sample per support point.

Only the *ranks* of the readings matter: ``D(v)`` depends exclusively on the
counts of readings ``<= v`` in each sample.  Sorting each sample once and
reading both empirical CDFs off the merged support therefore yields the same
numbers in ``O((m + n) log(m + n))`` time.  The statistic is consequently
invariant to where the clock face starts and to the order in which
same-valued readings arrive -- properties the reference has only up to
floating-point noise.

The returned value is a correctly rounded binary64 ratio of two exact
integers (``hi - lo`` over ``len(x) * len(y)``), so it agrees with the
rational value to well below the required 1e-12 absolute error.
"""

from __future__ import annotations

import numpy as np

__all__ = [
    "kuiper",
    "kuiper_two_sample",
    "kuiper_statistic",
    "compute_kuiper",
]


def kuiper_two_sample(x, y) -> float:
    """Return the two-sample Kuiper statistic of integer samples ``x`` and ``y``.

    ``x`` and ``y`` are one-dimensional sequences (or arrays) of readings.
    Ties are honoured: the empirical CDFs use the ``<=`` convention, exactly
    like the reference implementation.
    """
    xs = np.sort(np.asarray(x).ravel())
    ys = np.sort(np.asarray(y).ravel())
    nx = int(xs.size)
    ny = int(ys.size)

    # Edge behaviour mirrors the reference: an empty support (both samples
    # empty) gives 0, while exactly one empty sample yields an undefined
    # (NaN) statistic because an empirical CDF is not defined.
    if nx == 0 and ny == 0:
        return 0.0
    if nx == 0 or ny == 0:
        return float("nan")

    support = np.union1d(xs, ys)
    # Counts of readings <= v in each sample at every support point.
    cx = np.searchsorted(xs, support, side="right").astype(np.int64)
    cy = np.searchsorted(ys, support, side="right").astype(np.int64)

    # num[v] / (nx * ny) == mean(x <= v) - mean(y <= v), exactly.
    num = cx * ny - cy * nx
    hi = int(num.max())
    lo = int(num.min())
    # The reference clamps the running difference at zero on both sides.
    if hi < 0:
        hi = 0
    if lo > 0:
        lo = 0

    # Single correctly rounded conversion of an exact rational.
    return (hi - lo) / (nx * ny)


# Convenient aliases for callers that expect any of the common spellings.
kuiper = kuiper_two_sample
kuiper_statistic = kuiper_two_sample
compute_kuiper = kuiper_two_sample
