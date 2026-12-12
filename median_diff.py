"""Exact median of all pairwise differences between two groups of readings.

Problem
-------
Two groups of readings (the acceptance fixtures use 1900 and 958 points) whose
values may legitimately exceed ``2**53``.  We need

    median({ a_i - b_j : 0 <= i < n, 0 <= j < m })

with multiplicity preserved (a reading that repeats is counted once per
occurrence) and, for an even number of differences, the mean of the two middle
values.

Why the obvious approach is wrong here
--------------------------------------
The published reference material (``S05.py``) builds the full difference
matrix ``(a[:, None] - b).ravel()`` and calls ``numpy.median``.  At the
acceptance size that is ``1900 * 958 = 1_820_200`` values (~14.5 MiB as
``int64``): far over the 1 MiB temporary-allocation budget.  And any route
through ``float64`` cannot represent readings above ``2**53`` exactly.

This module never materialises the difference matrix.  It

* puts every reading over a common denominator so all values become exact
  integers (``int`` / ``float`` / ``Decimal`` / ``Fraction`` inputs alike),
* binary-searches the k-th smallest difference, counting pairs with
  ``a_i - b_j <= x`` by a monotone two-pointer sweep over the sorted groups,
* derives the median from the two central order statistics.

Peak temporary allocation is O(n + m) integer objects -- a few hundred KiB at
the fixture sizes -- and the median is returned exactly, so its error against
the true value is 0.

Complexity: O((n + m) * log(width)) where width is the span of the difference
range, plus O(n log n + m log m) for the sorts.
"""

from __future__ import annotations

import operator
from decimal import Decimal
from fractions import Fraction
from math import gcd, isfinite

__all__ = [
    "median_pairwise_difference",
    "median_pairwise_difference_float",
    "median_of_pairwise_differences",
    "pairwise_median",
    "median_diff",
    "solve",
]


# ---------------------------------------------------------------------------
# exact input normalisation
# ---------------------------------------------------------------------------

def _num_den(value):
    """Return ``(numerator, denominator)`` with ``value == num / den`` exactly.

    ``den`` is always positive.  A ``float`` is read as the exact binary
    rational it carries, so no low-order bit is invented or lost.
    """
    if type(value) is int:
        return value, 1
    if isinstance(value, bool):
        return int(value), 1
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError(f"readings must be finite, got {value!r}")
        return value.as_integer_ratio()
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"readings must be finite, got {value!r}")
        return value.as_integer_ratio()
    if isinstance(value, Fraction):
        return value.numerator, value.denominator
    try:
        index = operator.index(value)  # numpy integers and other int-likes
    except TypeError:
        pass
    else:
        return int(index), 1

    # numpy floating scalars (np.float32/float64) expose as_integer_ratio
    as_ratio = getattr(value, "as_integer_ratio", None)
    if callable(as_ratio):
        num, den = as_ratio()
        return int(num), int(den)
    raise TypeError(f"reading is not a real number: {value!r}")


def _as_sequence(group):
    """Return a re-iterable, re-len-able view of a reading group.

    NumPy arrays and other sequences are used in place; one-shot iterables are
    materialised once.  Nothing is copied for sequences, which keeps the
    temporary-allocation footprint at O(n + m) regardless of input type.
    """
    if hasattr(group, "__len__") and hasattr(group, "__getitem__"):
        if len(group) == 0:
            raise ValueError("reading group must not be empty")
        return group
    try:
        lst = list(group)
    except TypeError:
        raise TypeError(f"reading group is not iterable: {group!r}") from None
    if not lst:
        raise ValueError("reading group must not be empty")
    return lst


def _normalise(groups):
    """Return ``(scaled_integer_groups, common_denominator)``.

    ``reading == scaled_reading / denominator`` exactly for every reading.
    The input sequence is walked twice (once for the denominator, once to
    scale); only the resulting O(n + m) integers are retained.
    """
    seqs = [_as_sequence(group) for group in groups]

    denominator = 1
    for seq in seqs:  # pass 1: least common multiple of denominators
        for value in seq:
            den = _num_den(value)[1]
            if den != 1:
                denominator = denominator // gcd(denominator, den) * den

    scaled = []
    if denominator == 1:
        for seq in seqs:
            row = []
            for value in seq:
                row.append(value if type(value) is int else _num_den(value)[0])
            scaled.append(row)
    else:
        for seq in seqs:
            row = []
            for value in seq:
                num, den = _num_den(value)
                row.append(num * (denominator // den))
            scaled.append(row)
    return scaled, denominator


# ---------------------------------------------------------------------------
# order-statistic selection by counting pairs
# ---------------------------------------------------------------------------

def _count_le(a_sorted, b_sorted, x, stop_at):
    """Number of pairs with ``a_i - b_j <= x``, clamped at ``stop_at``.

    ``a_i - b_j <= x``  <=>  ``b_j >= a_i - x``.  Both groups are sorted, so
    as ``a`` grows the threshold ``a - x`` grows and the first qualifying
    index in ``b`` only moves forward: one monotone sweep counts everything.
    Counting returns early once the rank of interest is certainly reached.
    """
    m = len(b_sorted)
    j = 0
    total = 0
    for a in a_sorted:
        threshold = a - x
        while j < m and b_sorted[j] < threshold:
            j += 1
        total += m - j
        if total >= stop_at:
            return total
    return total


def _kth_smallest(a_sorted, b_sorted, k):
    """Exact k-th smallest difference (1-based rank ``k``)."""
    lo = a_sorted[0] - b_sorted[-1]   # smallest possible difference
    hi = a_sorted[-1] - b_sorted[0]   # largest possible difference
    while lo < hi:
        mid = (lo + hi) // 2
        if _count_le(a_sorted, b_sorted, mid, k) >= k:
            hi = mid
        else:
            lo = mid + 1
    return lo


# ---------------------------------------------------------------------------
# output presentation
# ---------------------------------------------------------------------------

def _present(value, output):
    if output == "fraction":
        return value
    if output == "float":
        return float(value)
    if output == "auto":
        if value.denominator == 1:
            return value.numerator
        try:
            approx = float(value)
        except OverflowError:  # magnitude beyond float range: keep it exact
            return value
        # return the float only when it is the exact median bit for bit
        return approx if Fraction(approx) == value else value
    raise ValueError("output must be 'auto', 'float' or 'fraction'")


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def median_pairwise_difference(first, second, *, output="auto"):
    """Exact median of ``{first_i - second_j}``.

    Parameters
    ----------
    first, second:
        Iterables of readings (``int``, ``float``, ``Decimal``, ``Fraction``
        or any ``__index__``-exposing type such as ``numpy.int64``).  Values
        above ``2**53`` are handled exactly; they are never routed through
        ``float`` unless the caller explicitly asks for a float result.
    output:
        ``'auto'`` (default) returns an ``int`` for an integral median, a
        ``float`` when that float is exact, and a :class:`~fractions.Fraction`
        otherwise.  ``'float'`` forces a float, ``'fraction'`` forces an exact
        :class:`~fractions.Fraction`.

    Notes
    -----
    The ``n * m`` difference matrix is never materialised; peak temporary
    allocation is proportional to the number of readings only.
    """
    (a_scaled, b_scaled), denominator = _normalise((first, second))
    a_sorted = sorted(a_scaled)
    b_sorted = sorted(b_scaled)

    total = len(a_sorted) * len(b_sorted)
    if total % 2:  # odd count: one central element
        k = (total + 1) // 2
        exact = Fraction(_kth_smallest(a_sorted, b_sorted, k), denominator)
    else:  # even count: mean of the two central elements
        k = total // 2
        lower = _kth_smallest(a_sorted, b_sorted, k)
        upper = _kth_smallest(a_sorted, b_sorted, k + 1)
        exact = Fraction(lower + upper, 2 * denominator)

    return _present(exact, output)


def median_pairwise_difference_float(first, second):
    """Same as :func:`median_pairwise_difference` but always returns a float."""
    return median_pairwise_difference(first, second, output="float")


# convenient aliases
median_of_pairwise_differences = median_pairwise_difference
pairwise_median = median_pairwise_difference
median_diff = median_pairwise_difference
solve = median_pairwise_difference


if __name__ == "__main__":  # pragma: no cover - manual smoke test
    print(median_pairwise_difference([5, 1, 3], [2, 8]))
