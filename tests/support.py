"""Shared deterministic fixtures and helpers for the test suite.

All data is local and exact (``fractions.Fraction``); nothing here touches
the network or any external target.
"""

import os
import sys
from fractions import Fraction
from itertools import product

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import RationalTape, Tapes, TokenTree  # noqa: E402
from block_decoder.synthetic import complete_tree  # noqa: E402

F = Fraction

# Token vocabulary used by the hand fixtures: A=0, B=1, END=2.
A, B, E = 0, 1, 2
TERM = E


def tapes_from(**lists) -> Tapes:
    """Build a Tapes bundle from raw value lists keyed by purpose name."""
    return Tapes.from_values(
        draft=lists.get("draft", ()),
        accept=lists.get("accept", ()),
        correct=lists.get("correct", ()),
        bonus=lists.get("bonus", ()),
    )


def grid2_trees() -> tuple[TokenTree, TokenTree]:
    """Aligned D=2 midpoint-grid fixture for exhaustive tape-combo checks.

    All CDF boundaries sit on the k/2 lattice and the only non-trivial
    residual is a deterministic END, so the 16 one-block grid scripts can be
    tallied exactly and compared with the branch-weighted checker.

    Target root : A 1/2, B 0,   END 1/2   (zero branch B)
    Draft root  : A 1/2, B 1/2, END 0     (zero branch END)
    Target (A,) : A 0,   B 1/2, END 1/2   (zero branch A; bonus stage)
    """
    target = TokenTree(
        "target-grid2",
        {
            (): {A: F(1, 2), B: F(0), E: F(1, 2)},
            (A,): {A: F(0), B: F(1, 2), E: F(1, 2)},
            (B,): {A: F(1, 2), B: F(0), E: F(1, 2)},
            (B, B): {B: F(1, 1)},
        },
    )
    draft = TokenTree(
        "draft-grid2",
        {
            (): {A: F(1, 2), B: F(1, 2), E: F(0)},
            (A,): {A: F(1, 1), B: F(0), E: F(0)},
            (B,): {A: F(1, 1), B: F(0), E: F(0)},
            (B, B): {B: F(1, 1)},
        },
    )
    return target, draft


def sixths_trees() -> tuple[TokenTree, TokenTree]:
    """Sixth-denominator fixture used by the hand-computed K=2 scenarios."""
    target = TokenTree(
        "target-sixths",
        {
            (): {A: F(2, 6), B: F(2, 6), E: F(2, 6)},
            (A,): {A: F(2, 6), B: F(2, 6), E: F(2, 6)},
            (A, B): {A: F(1, 6), B: F(4, 6), E: F(1, 6)},
        },
    )
    draft = TokenTree(
        "draft-sixths",
        {
            (): {A: F(3, 6), B: F(1, 6), E: F(2, 6)},
            (A,): {A: F(2, 6), B: F(3, 6), E: F(1, 6)},
        },
    )
    return target, draft


def zero_boundary_trees() -> tuple[TokenTree, TokenTree]:
    """Fixture where a zero-target-probability token can meet u=0 ties."""
    target = TokenTree(
        "target-zero",
        {
            (): {A: F(1, 2), B: F(0), E: F(1, 2)},
            (B,): {A: F(0), B: F(0), E: F(1, 1)},
            (B, B): {A: F(0), B: F(0), E: F(1, 1)},
        },
    )
    draft = TokenTree(
        "draft-zero",
        {
            (): {A: F(1, 2), B: F(1, 2), E: F(0)},
            (B,): {A: F(0), B: F(1, 1), E: F(0)},
        },
    )
    return target, draft


def zero_heavy_pair(max_depth: int = 8) -> tuple[TokenTree, TokenTree]:
    """Complete vocab-3 pair with deliberate zero patterns at the root."""

    def target_weight(prefix: tuple[int, ...], token: int) -> int:
        if len(prefix) == 0:
            return (3, 0, 2)[token]  # B has zero target mass at root
        # Deterministic mixed weights 0..4 elsewhere.
        h = 0x12345 ^ len(prefix)
        for x in prefix:
            h = (h * 1_000_003) ^ x
        h = (h * 1_000_003) ^ token
        return h % 5

    def draft_weight(prefix: tuple[int, ...], token: int) -> int:
        if len(prefix) == 0:
            return (2, 2, 0)[token]  # END has zero draft mass at root
        h = 0x67890 ^ len(prefix)
        for x in prefix:
            h = (h * 1_000_003) ^ x
        h = (h * 1_000_003) ^ token
        return h % 5

    target = complete_tree("target-zero-heavy", 3, max_depth, target_weight)
    draft = complete_tree("draft-zero-heavy", 3, max_depth, draft_weight)
    return target, draft


def rich_tapes() -> Tapes:
    """Generous deterministic bands for multi-block / checkpoint tests."""
    return Tapes.synthetic(
        draft_count=64,
        accept_count=64,
        correct_count=32,
        bonus_count=32,
        modulus=97,
        seed=20261205,
    )


def grid_combos(values: list[Fraction], *purposes: str) -> list[tuple[Fraction, ...]]:
    """All combinations of ``values`` for the given purpose draw slots."""
    return list(product(values, repeat=len(purposes)))


def assert_support_invariant(decoder, result) -> None:
    """Every emitted token must have strictly positive target probability.

    Holds for synthetic interior tapes (no exact-zero draws); see the
    dedicated zero-boundary test for the explicit u=0 tie convention.
    """
    prefix: tuple[int, ...] = ()
    for token in result.tokens:
        p = decoder.target.prob(prefix, token)
        assert p > 0, f"token {token} at prefix {prefix} has target prob {p}"
        prefix = prefix + (token,)
