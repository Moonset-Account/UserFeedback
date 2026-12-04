"""Deterministic local synthetic data builders (no network, no random seed
state beyond a fixed integer mixer).

These produce small *complete* rational trees (a distribution at every
prefix up to a depth) and deterministic rational bands, so tests can cover
multi-block interleaving, zero branches and early termination with fully
auditable exact arithmetic.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import product

from .rational import Fraction
from .tapes import RationalTape
from .trees import TokenTree

WeightFn = Callable[[tuple[int, ...], int], int]


def mix_int(prefix: tuple[int, ...], token: int, seed: int) -> int:
    """Deterministic 32-bit mixer for a prefix/token pair (no hash randomness)."""
    h = (int(seed) ^ 0x9E3779B9) & 0xFFFFFFFF
    for x in prefix:
        h = ((h * 1_000_003) ^ int(x)) & 0xFFFFFFFF
    h = ((h * 1_000_003) ^ int(token)) & 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    return h


def deterministic_weight_fn(seed: int = 20261205, modulus: int = 5) -> WeightFn:
    """Weights in ``0..modulus``; zero weights create explicit zero branches."""

    def weight_fn(prefix: tuple[int, ...], token: int) -> int:
        return mix_int(prefix, token, seed) % (modulus + 1)

    return weight_fn


def uniform_weight_fn(prefix: tuple[int, ...], token: int) -> int:
    return 1


def complete_tree(
    name: str,
    vocab_size: int,
    max_depth: int,
    weight_fn: WeightFn | None = None,
    *,
    include_zero_entries: bool = True,
) -> TokenTree:
    """Build a complete :class:`TokenTree` over tokens ``0..vocab_size-1``.

    A node exists for every prefix of length ``0 .. max_depth-1``.  Each
    node's probabilities are exact ``weight(prefix, t) / sum_t weights``;
    weights may be zero (zero-probability branches).  If a user weight
    function returns all zeros for a node, the builder falls back to a unit
    mass on token 0 so the tree remains a valid probability tree.
    """
    if vocab_size < 1:
        raise ValueError("vocab_size must be >= 1")
    if max_depth < 1:
        raise ValueError("max_depth must be >= 1")
    if weight_fn is None:
        weight_fn = uniform_weight_fn

    tables: dict[tuple[int, ...], dict[int, Fraction]] = {}
    for length in range(max_depth):
        for prefix in product(range(vocab_size), repeat=length):
            prefix = tuple(prefix)
            weights = [int(weight_fn(prefix, t)) for t in range(vocab_size)]
            total = sum(weights)
            if total <= 0:
                # A distribution needs positive mass somewhere.  The bundled
                # mixer can theoretically zero every weight at a deep node;
                # fall back to a deterministic unit mass on token 0 rather
                # than failing a long exhaustive sweep.
                weights[0] = 1
                total = 1
            node: dict[int, Fraction] = {}
            for t, w in enumerate(weights):
                if w == 0 and not include_zero_entries:
                    continue
                node[t] = Fraction(w, total)
            tables[prefix] = node
    return TokenTree(name=name, tables=tables)


def paired_synthetic_trees(
    vocab_size: int = 3,
    max_depth: int = 6,
    *,
    target_seed: int = 11,
    draft_seed: int = 29,
) -> tuple[TokenTree, TokenTree]:
    """A matched target/draft pair of complete deterministic trees."""
    target = complete_tree(
        "target-synth", vocab_size, max_depth,
        deterministic_weight_fn(target_seed, modulus=5),
    )
    draft = complete_tree(
        "draft-synth", vocab_size, max_depth,
        deterministic_weight_fn(draft_seed, modulus=5),
    )
    return target, draft


def deterministic_band(
    name: str,
    count: int,
    *,
    modulus: int = 97,
    seed: int = 7,
    salt: int = 0,
) -> RationalTape:
    """A deterministic interior rational band ``(n+1)/(modulus+1)`` values."""
    state = (seed + salt) & 0x7FFFFFFF
    values: list[Fraction] = []
    for _ in range(count):
        state = (state * 1_103_515_245 + 12_345) & 0x7FFFFFFF
        n = state % modulus
        values.append(Fraction(n + 1, modulus + 1))
    return RationalTape(name, values)
