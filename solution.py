"""Mutual information of a weighted joint distribution over relabeled classes.

Given paired categorical observations (a[k], b[k]) with integer frequency
weights w[k], both sides may be relabeled arbitrarily; the joint frequency
table -- and hence the mutual information -- is invariant.  Only pairs that
actually occur contribute.  Natural logarithms are used (result in nats).

Memory stays small: observations are folded into a single dict keyed by a
packed integer, and the final reduction uses math.fsum over a generator, so
no large intermediate arrays are materialized.
"""

import math

_SHIFT = 32  # class indices are well below 2**32


def mutual_information(a, b, w):
    """Return MI (nats) of the weighted joint distribution of (a, b).

    a, b, w: equal-length iterables of nonnegative integers (class ids and
    frequency weights).  Unobserved (i, j) pairs contribute nothing.
    """
    counts = {}
    total = 0
    for ai, bi, wi in zip(a, b, w):
        ai = int(ai)
        bi = int(bi)
        wi = int(wi)
        if wi == 0:
            continue
        key = (ai << _SHIFT) | bi
        counts[key] = counts.get(key, 0) + wi
        total += wi
    if total == 0:
        return 0.0

    rows = {}
    cols = {}
    for key, c in counts.items():
        i = key >> _SHIFT
        j = key & ((1 << _SHIFT) - 1)
        rows[i] = rows.get(i, 0) + c
        cols[j] = cols.get(j, 0) + c

    mask = (1 << _SHIFT) - 1

    def terms():
        for key, c in counts.items():
            i = key >> _SHIFT
            j = key & mask
            # exact integer ratio, correctly rounded on float division
            yield c * math.log((c * total) / (rows[i] * cols[j]))

    return math.fsum(terms()) / total
