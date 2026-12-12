"""Command-line driver: exact median of all pairwise reading differences.

Mirrors the interface of the published reference material ``S05.py`` so the
two can be run side by side::

    python3 S05.py 1 17          # reference (float64, full n*m matrix)
    python3 solve.py 1 17        # this implementation (exact, O(n+m) memory)

The reported ``value`` is the exact median of ``{a_i - b_j}`` for the fixture
selected by ``tier`` / ``seed``.  ``median`` is the same number as a float when
that float is exact (which it is for every integer fixture), and the JSON keeps
``exact`` as a string so nothing is rounded away in transit.
"""

from __future__ import annotations

import argparse
import json
from fractions import Fraction
from statistics import median as _median

import numpy as np

from median_diff import median_pairwise_difference


def fixture(rng, tier):
    """Same fixtures as ``S05.fixture`` (tier 0: 17 points, tiers 1-2: 1900)."""
    n = 17 if not tier else 1900
    a = rng.integers(-70, 70, n, dtype=np.int64) * 90 + (2 ** 53 if tier else 0)
    b = rng.integers(-100, 100, n // 2 + 8, dtype=np.int64) * 80 + (2 ** 53 if tier else 0)
    return a, b


def exact_median(a, b):
    """Run the implementation and return the median as an exact Fraction."""
    return median_pairwise_difference(a, b, output="fraction")


def _jsonable(value: Fraction):
    if value.denominator == 1:
        return value.numerator
    return float(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)

    a, b = fixture(np.random.default_rng(args.seed), args.tier)

    timings = []
    value = None
    from time import perf_counter_ns

    for _ in range(max(1, args.repeats)):
        start = perf_counter_ns()
        value = exact_median(a, b)
        timings.append((perf_counter_ns() - start) / 1e6)

    payload = {
        "shape": [1],
        "values": [_jsonable(value)],
        "exact": f"{value.numerator}/{value.denominator}",
        "n": int(len(a)),
        "m": int(len(b)),
        "solver_ms": _median(timings),
    }
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
