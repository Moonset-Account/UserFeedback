"""Deterministic local synthetic data for validation and demos.

No network or external data is involved: all weights, biases and activations
come from a seeded :class:`random.Random`.
"""
from __future__ import annotations

import random
from typing import Sequence

from .spec import DivisionSpec, LayerSpec, Pair

__all__ = [
    "build_demo_layers",
    "make_sample",
    "make_batch",
    "reference_forward",
    "reference_inverse",
]


def make_sample(
    rng: random.Random,
    dim: int,
    *,
    low: int = -24,
    high: int = 24,
    large: bool = False,
) -> Pair:
    if large:
        # Arbitrary-precision boundary values (far beyond 64-bit range).
        base = 10 ** rng.randint(120, 300)
        left = tuple(rng.choice([-1, 1]) * base + rng.randint(-999, 999) for _ in range(dim))
        right = tuple(rng.choice([-1, 1]) * base + rng.randint(-999, 999) for _ in range(dim))
    else:
        left = tuple(rng.randint(low, high) for _ in range(dim))
        right = tuple(rng.randint(low, high) for _ in range(dim))
    return (left, right)


def make_batch(
    seed: int,
    n_samples: int,
    dim: int,
    *,
    large_indices: Sequence[int] = (),
) -> list[tuple[str, Pair]]:
    rng = random.Random(seed)
    batch: list[tuple[str, Pair]] = []
    for k in range(n_samples):
        pair = make_sample(rng, dim, large=(k in set(large_indices)))
        batch.append((f"s{k}", pair))
    return batch


def build_demo_layers(seed: int = 20261205, dim: int = 4) -> list[LayerSpec]:
    """Three layers exercising mixed divisors, no-division and uniform division.

    Division component indices are adapted to ``dim`` so the builder works
    for any ``dim >= 1`` used by the boundary tests.
    """
    rng = random.Random(seed)

    def matrix(rows: int, cols: int, lo: int, hi: int) -> tuple[tuple[int, ...], ...]:
        return tuple(tuple(rng.randint(lo, hi) for _ in range(cols)) for _ in range(rows))

    # Mixed-radix layer: use up to two distinct components (prefer 1 and 3).
    mixed_idx = [i for i in (1, 3) if i < dim]
    if not mixed_idx:
        mixed_idx = [0]
    mixed_divs = {i: d for i, d in zip(mixed_idx, (3, 5))}

    # Uniform-divisor layer: prefer components 0 and 2 when available.
    uniform_idx = [i for i in (0, 2) if i < dim] or [0]

    l0 = LayerSpec(
        name="affine-mixed-div",
        weight=matrix(dim, dim, -2, 2),
        bias=tuple(rng.randint(-4, 4) for _ in range(dim)),
        divisions=mixed_divs,  # mixed radices on selected components
    )
    l1 = LayerSpec(
        name="affine-only",
        weight=matrix(dim, dim, -1, 1),
        bias=tuple(rng.randint(-3, 3) for _ in range(dim)),
        divisions=None,
    )
    l2 = LayerSpec(
        name="affine-uniform-div7",
        weight=matrix(dim, dim, -2, 2),
        bias=tuple(rng.randint(-5, 5) for _ in range(dim)),
        divisions=DivisionSpec.uniform(uniform_idx, 7),
    )
    return [l0, l1, l2]


def reference_forward(spec: LayerSpec, pair: Pair) -> tuple[Pair, tuple[int, ...]]:
    """Independent straightforward oracle for one layer's forward math."""
    left, right = pair
    assert len(left) == spec.left_dim and len(right) == spec.right_dim
    added: list[int] = []
    for i in range(spec.left_dim):
        value = spec.bias[i]
        for j in range(spec.right_dim):
            value += spec.weight[i][j] * right[j]
        added.append(left[i] + value)
    transformed = list(added)
    digits: list[int] = []
    for i, d in zip(spec.divided_indices, spec.divisors):
        q = added[i] // d
        r = added[i] - q * d  # == added[i] % d, floor convention
        transformed[i] = q
        digits.append(r)
    return ((tuple(right), tuple(transformed))), tuple(digits)


def reference_inverse(spec: LayerSpec, output: Pair, digits: Sequence[int]) -> Pair:
    """Independent oracle for one layer's inverse."""
    out_left, out_right = output
    original_right = out_left
    restored_left = list(out_right)
    for i, d, r in zip(spec.divided_indices, spec.divisors, digits):
        restored_left[i] = restored_left[i] * d + r
    original_left = [
        restored_left[i]
        - (spec.bias[i] + sum(spec.weight[i][j] * original_right[j] for j in range(spec.right_dim)))
        for i in range(spec.left_dim)
    ]
    return (tuple(original_left), tuple(original_right))
