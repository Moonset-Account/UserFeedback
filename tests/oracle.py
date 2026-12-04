"""Independent exhaustive oracle and synthetic helpers for the test suite.

This module is *test-only* infrastructure.  It deliberately uses a totally
different method from ``freqcompiler``: it enumerates every integer composition
of the budget and scores each feasible vector by the exact integer product
``prod f_i ** c_i``, then keeps the lexicographically smallest maximizer.
"""

from __future__ import annotations

import itertools
import math
import random
from typing import Sequence


def compositions(vocab_size: int, total: int):
    """Yield every tuple ``f`` of length ``V`` with ``f[i] >= 0`` and sum ``N``."""
    if vocab_size == 0:
        return
    if vocab_size == 1:
        yield (total,)
        return
    # Stars and bars: choose V-1 cut positions among N+V-1.
    for cuts in itertools.combinations(range(total + vocab_size - 1), vocab_size - 1):
        previous = -1
        vec = []
        for cut in cuts + (total + vocab_size - 1,):
            vec.append(cut - previous - 1)
            previous = cut
        yield tuple(vec)


def feasible(
    freq: Sequence[int],
    counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
) -> bool:
    if sum(freq) != total:
        return False
    for i, f in enumerate(freq):
        if i in disabled_indices:
            # Disabled tokens are forced to zero ...
            if f != 0:
                return False
            # ... and a token that also appeared makes the spec contradictory.
            if counts[i] > 0:
                return False
        if counts[i] > 0 and i not in disabled_indices and f < 1:
            return False
    return True


def objective_product(freq: Sequence[int], counts: Sequence[int]) -> int:
    """Exact encoding-probability numerator ``prod f_i**c_i``."""
    product = 1
    for f, c in zip(freq, counts):
        product *= pow(f, c)  # pow(0, 0) == 1
    return product


def brute_force_lex_min(
    counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
):
    """Return the lexicographically smallest optimal frequency vector.

    Raises ``ValueError`` if no feasible vector exists.
    """
    v_size = len(counts)
    best_vec = None
    best_product = None
    for freq in compositions(v_size, total):
        if not feasible(freq, counts, total, disabled_indices):
            continue
        prod = objective_product(freq, counts)
        if (
            best_product is None
            or prod > best_product
            or (prod == best_product and freq < best_vec)
        ):
            best_product = prod
            best_vec = freq
    if best_vec is None:
        raise ValueError("no feasible frequency vector")
    return best_vec


def naive_float_greedy(
    counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
) -> tuple[int, ...]:
    """A deliberately naive float-log marginal greedy (for contrast tests).

    Uses ``math.log`` ordering with Python's default float comparison and the
    same index tie direction.  It is NOT the implementation under test; it is
    a baseline used to demonstrate why exact integer comparison matters on
    adversarial close schemes.
    """
    v = len(counts)
    freq = [0] * v
    appeared = 0
    for i, c in enumerate(counts):
        if i not in disabled_indices and c > 0:
            freq[i] = 1
            appeared += 1
    remaining = total - appeared
    for _ in range(remaining):
        best_i = None
        best_g = None
        for i in range(v):
            if i in disabled_indices:
                continue
            f = freq[i]
            c = counts[i]
            if c == 0:
                g = 0.0
            elif f == 0:
                g = math.inf
            else:
                g = c * math.log((f + 1) / f)
            # tie -> larger index first (same convention as the module)
            if best_g is None or g > best_g or (g == best_g and i > best_i):
                best_g, best_i = g, i
        freq[best_i] += 1
    return tuple(freq)


def random_case(rng: random.Random, max_v: int = 6, max_n: int = 10, max_c: int = 5):
    v = rng.randint(1, max_v)
    n = rng.randint(1, max_n)
    counts = tuple(rng.randint(0, max_c) for _ in range(v))
    disabled = frozenset(i for i in range(v) if rng.random() < 0.2)
    return counts, n, disabled
