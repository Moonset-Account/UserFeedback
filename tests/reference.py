"""Test-side single-process reference for the statistics module.

Nothing in here is imported by ``normstats``; it is an independent, naive
implementation used to check the sharded coordinator against the numbers a
single process would obtain by concatenating all valid samples.

Both functions deliberately take a *flattened* list of values so that a test
can express the expected answer without reusing the module's formulas.
"""

from __future__ import annotations

import math
from typing import Iterable, List, Sequence, Tuple


def ref_mean_popvar(values: Sequence[float]) -> Tuple[float, float]:
    """Population mean and variance of the given samples."""
    if not values:
        return 0.0, 0.0
    n = len(values)
    mean = math.fsum(values) / n
    var = math.fsum((v - mean) ** 2 for v in values) / n
    return mean, var


def ref_unbiased_var(values: Sequence[float]) -> float:
    """Unbiased sample variance (n - 1 denominator); NaN under two samples."""
    n = len(values)
    if n < 2:
        return float("nan")
    mean = math.fsum(values) / n
    return math.fsum((v - mean) ** 2 for v in values) / (n - 1)


def ref_running(chunks: Iterable[Sequence[float]]) -> List[float]:
    """Unbiased running variance after each chunk, single process.

    Chunks with fewer than two samples in total leave the previous value
    untouched, mirroring the "keep the old value" rule; the returned list has
    one entry per chunk (the running variance *after* that chunk closed).
    """
    seen: List[float] = []
    out: List[float] = []
    current = 0.0
    for chunk in chunks:
        seen.extend(chunk)
        if len(seen) >= 2:
            current = ref_unbiased_var(seen)
        out.append(current)
    return out


class SplitRNG:
    """Tiny deterministic LCG so pilots do not need the ``random`` module."""

    def __init__(self, seed: int = 12345):
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        return self.state / 0x7FFFFFFF

    def uniform(self, low: float, high: float) -> float:
        return low + (high - low) * self.next()

    def randint(self, low: int, high: int) -> int:
        return low + int(self.next() * (high - low + 1)) % (high - low + 1)
