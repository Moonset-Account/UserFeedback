"""Two-segment Bernoulli profile log-likelihood gain, evaluated in O(n).

Per batch ``k`` we are given an alarm count ``a[k]`` and an observation count
``m[k]`` (``m[k] >= a[k]``; counts may differ from batch to batch).  For ``x``
alarms out of ``v`` observations the Bernoulli log-likelihood is

    LL(x, v) = x * log(x / v) + (v - x) * log((v - x) / v)      (0 * log 0 := 0)

and for a split after record ``i`` -- records ``[0, i)`` left, ``[i, n)`` right
-- the reported quantity is the gain of the best two-segment fit over the best
single-segment fit of the whole record:

    gain_i = LL(a[:i], m[:i]) + LL(a[i:], m[i:]) - LL(A, M),   A = a.sum(), M = m.sum()

A split is legal when both sides keep at least ``MIN_SIDE`` records, so values
are reported for ``i = MIN_SIDE .. n - MIN_SIDE`` in increasing order (that is
``n - 2*MIN_SIDE + 1`` readings, none when the record is too short to split).

Both segments are characterised by prefix sums alone, so every cut is O(1):
two cumulative scans plus a single pass over the legal cuts, instead of the
reference's re-summation of both sides at every cut.  Per cut there are four
``x * log(x / v)`` products per side, which a single vectorized pass (or one
list comprehension) handles.  The term pairing ``(t1 + t2) + (t3 + t4) - base``
is kept exactly as in the reference, and each product is evaluated as
``x * log(x / v)``, so readings reproduce the reference bit for bit rather than
only to the required 1e-8 absolute/relative tolerance.

numpy is never imported here.  If the caller already has it loaded (the common
case: the task fixture builds its data with numpy) the vectorized path is used;
otherwise a plain-Python path runs, which is still roughly 20x faster than the
reference but is only a fallback, since the reference quantity itself needs
numpy.
"""

import sys
from itertools import accumulate
from math import log

MIN_SIDE = 3

__all__ = ["MIN_SIDE", "gains", "fixture"]


def gains(alarms, observations, min_side=MIN_SIDE):
    """Gain at every legal split point, in order of increasing split index.

    ``alarms`` / ``observations`` hold the per-batch alarm and observation
    counts (sequences or numpy arrays of equal length).  Split ``i`` puts
    records ``[0, i)`` on the left and ``[i, n)`` on the right and is legal
    when both sides keep at least ``min_side`` records.

    Returns a plain list of floats.
    """
    numpy = sys.modules.get("numpy")
    if numpy is not None:
        result = _numpy_gains(numpy, alarms, observations, min_side)
        if result is not None:
            return result
    return _python_gains(alarms, observations, min_side)


# --------------------------------------------------------------------------- #
# vectorized path (only when the caller already imported numpy)
# --------------------------------------------------------------------------- #

def _numpy_gains(np, alarms, observations, min_side):
    a = np.asarray(alarms)
    m = np.asarray(observations)
    if a.ndim != 1 or m.ndim != 1 or a.size != m.size:
        raise ValueError("alarms and observations must be 1-d and the same length")
    _check_min_side(min_side)
    n = a.size
    lo = int(min_side)
    hi = n - lo                         # highest legal split index
    if hi < lo:
        return []
    if a.size and (a.min() < 0 or m.min() < 0):
        raise ValueError("counts must be non-negative")
    if a.size and bool((m < a).any()):
        raise ValueError("observations must be at least the alarm count")

    af = a.astype(np.float64, copy=False)
    mf = m.astype(np.float64, copy=False)
    at = float(af.sum())
    mt = float(mf.sum())
    if not (at > 0 and mt > at):
        return None                     # degenerate totals: term-by-term path

    # prefix totals of the first i records, for i = lo .. n - lo
    left_a = np.cumsum(af)[lo - 1:hi]
    left_m = np.cumsum(mf)[lo - 1:hi]
    right_a = at - left_a
    right_m = mt - left_m
    left_q = left_m - left_a            # left non-alarms
    right_q = right_m - right_a         # right non-alarms

    if (left_a.min() <= 0 or right_a.min() <= 0
            or left_q.min() <= 0 or right_q.min() <= 0):
        return None                     # a zero side count: term-by-term path

    base = _ll_positive(at, mt)
    left = (left_a * np.log(left_a / left_m)) + (left_q * np.log(left_q / left_m))
    right = (right_a * np.log(right_a / right_m)) + (right_q * np.log(right_q / right_m))
    return (left + right - base).tolist()


# --------------------------------------------------------------------------- #
# plain-python path (no third-party imports at all)
# --------------------------------------------------------------------------- #

def _python_gains(alarms, observations, min_side):
    a = alarms.tolist() if hasattr(alarms, "tolist") else list(alarms)
    m = observations.tolist() if hasattr(observations, "tolist") else list(observations)
    n = len(a)
    if n != len(m):
        raise ValueError("alarms and observations must have the same length")
    _check_min_side(min_side)
    lo = int(min_side)
    hi = n - lo
    if hi < lo:
        return []
    if min(a, default=0) < 0 or min(m, default=0) < 0:
        raise ValueError("counts must be non-negative")

    pa = list(accumulate(a))
    pm = list(accumulate(m))
    at = pa[-1]
    mt = pm[-1]
    left_a = pa[lo - 1:hi]
    left_m = pm[lo - 1:hi]

    right_a = [at - x for x in left_a]
    right_m = [mt - v for v in left_m]
    left_q = [v - x for x, v in zip(left_a, left_m)]
    right_q = [v - x for x, v in zip(right_a, right_m)]

    if at > 0 and mt > at and min(left_a) > 0 and min(left_q) > 0 and min(right_q) > 0:
        base = at * log(at / mt) + (mt - at) * log((mt - at) / mt)
        log_ = log
        return [(x1 * log_(x1 / v1) + q1 * log_(q1 / v1))
                + (x2 * log_(x2 / v2) + q2 * log_(q2 / v2)) - base
                for x1, q1, x2, q2, v1, v2
                in zip(left_a, left_q, right_a, right_q, left_m, right_m)]

    # term-by-term fallback, applying 0 * log 0 == 0 on each side separately
    base = _ll(at, mt)
    out = []
    append = out.append
    for x1, v1 in zip(left_a, left_m):
        append(_ll(x1, v1) + _ll(at - x1, mt - v1) - base)
    return out


def _ll_positive(x, v):
    """x*log(x/v) + (v-x)*log((v-x)/v) for x, v-x both positive."""
    return x * log(x / v) + (v - x) * log((v - x) / v)


def _ll(x, v):
    """Same, but 0*log(0) is taken as 0."""
    total = 0.0
    if x:
        total += x * log(x / v)
    if v != x:
        total += (v - x) * log((v - x) / v)
    return total


def _check_min_side(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("min_side must be a positive integer")


# --------------------------------------------------------------------------- #
# reference-compatible fixture / CLI
# --------------------------------------------------------------------------- #

def fixture(rng, tier):
    """Same data contract as the shipped reference fixture: (data, compute)."""
    n = 36 if not tier else 6200
    a = rng.integers(1, 100, n)
    m = rng.integers(1, 8, n) + a
    return ({"alarms": a, "observations": m, "tier": tier}, lambda: gains(a, m))


def summarize(compute, repeat=1, print_all=False):
    """Mirror of the reference summarizer, reporting this implementation's timing."""
    import json
    from statistics import median
    from time import perf_counter_ns

    readings = []
    result = None
    for _ in range(repeat):
        start = perf_counter_ns()
        result = compute()
        readings.append((perf_counter_ns() - start) / 1e6)
    values = result if print_all else result[:12]
    print(json.dumps({"shape": [len(result)], "values": values,
                      "solution_ms": median(readings)},
                     ensure_ascii=False, allow_nan=False))


def _main():
    import argparse

    parser = argparse.ArgumentParser(description="two-segment Bernoulli likelihood gain")
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=1)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    import numpy as np

    _, compute = fixture(np.random.default_rng(args.seed), args.tier)
    summarize(compute, max(1, args.repeats), args.all)


if __name__ == "__main__":
    _main()
