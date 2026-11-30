"""Shared, local-only test helpers (synthetic data + brute-force oracle).

Importing this module also puts the workspace root on ``sys.path`` so the
``balance`` package resolves under both ``python3 -m unittest discover -s
tests`` and direct execution, including ``python3 -I`` (isolated mode drops the
current directory from ``sys.path``).
"""

import os
import random
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from balance import (  # noqa: E402
    INF,
    NEG_INF,
    IntegerInterval,
    Summary,
    concat,
    evaluate,
    leaf_summary,
)

OPS = ("add", "sub", "reset")


def make_row(rng, bound=64):
    """One random record with small, hand-checkable integer parameters."""

    op = rng.choice(OPS)
    lo = rng.randint(-bound, bound)
    hi = rng.randint(lo, lo + 2 * bound)
    c = rng.randint(-2 * bound, 2 * bound)
    return {"op": op, "c": c, "lo": lo, "hi": hi}


def make_rows(n, seed):
    rng = random.Random(seed)
    return [make_row(rng) for _ in range(n)]


def brute_apply(rows, start_value, start=0, end=None):
    """Reference implementation: execute records one by one in row order."""

    if end is None:
        end = len(rows)
    x = start_value
    for row in rows[start:end]:
        x = evaluate(leaf_summary(row), x)
    return x


def brute_summary(rows, start=0, end=None):
    """Reference summary: fold leaf summaries with the same monoid."""

    if end is None:
        end = len(rows)
    summary = Summary(1, 0, NEG_INF, INF)
    for row in rows[start:end]:
        summary = concat(summary, leaf_summary(row))
    return summary


def brute_preimage(rows, target_lo, target_hi, start=0, end=None, domain=None):
    """Reference reverse lookup by exhaustive scan over a finite domain."""

    if domain is None:
        domain = IntegerInterval(-500, 500)
    hits = [
        x
        for x in range(domain.lo, domain.hi + 1)
        if target_lo <= brute_apply(rows, x, start, end) <= target_hi
    ]
    if not hits:
        from balance.interval import EMPTY_INTERVAL

        return EMPTY_INTERVAL
    return IntegerInterval(hits[0], hits[-1])
