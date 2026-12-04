"""Exact rational primitives for the block speculative decoder.

Every probability and every random draw in this package is an
:class:`fractions.Fraction`; all comparisons are exact (no floating point).
"""

from __future__ import annotations

from fractions import Fraction
from collections.abc import Mapping, Sequence
from typing import Any

ZERO = Fraction(0, 1)
ONE = Fraction(1, 1)


def as_fraction(value: Any) -> Fraction:
    """Coerce int/str/Fraction (and exact Fraction(float)) into a Fraction."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # pragma: no cover - defensive
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value.strip())
    if isinstance(value, float):
        # Fraction(float) is exact for the binary value the float denotes.
        return Fraction(value)
    raise TypeError(f"cannot convert {value!r} ({type(value).__name__}) to Fraction")


def normalize_distribution(
    dist: Mapping[Any, Any],
    *,
    what: str = "distribution",
) -> dict[int, Fraction]:
    """Validate and copy a token distribution as ``{token: Fraction}``.

    Token keys are coerced to ``int``.  Probabilities must be non-negative
    and sum to exactly 1.  Explicit zero entries are retained so that
    zero-probability branches stay visible to callers and checkers.
    """
    out: dict[int, Fraction] = {}
    total = ZERO
    for token, prob in dist.items():
        try:
            tid = int(token)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{what}: token key {token!r} is not an integer") from exc
        p = as_fraction(prob)
        if p < ZERO:
            raise ValueError(f"{what}: probability for token {tid} is negative: {p}")
        if tid in out:
            raise ValueError(f"{what}: duplicate token {tid}")
        out[tid] = p
        total += p
    if total != ONE:
        raise ValueError(f"{what}: probabilities must sum to 1 exactly, got {total}")
    return out


def inverse_cdf_token(dist: Mapping[int, Fraction], u: Fraction) -> int:
    """Inverse-CDF sample with an exact rational uniform draw ``u in [0, 1)``.

    Token ``t`` owns the half-open interval ``[C_prev, C)`` where
    ``C = sum`` of probabilities up to and including ``t``.  The first token
    whose cumulative mass is strictly greater than ``u`` is returned, so a
    draw sitting exactly on a cumulative boundary is assigned to the next
    token (boundary belongs to the right interval).
    """
    if not dist:
        raise ValueError("cannot sample from an empty distribution")
    u = as_fraction(u)
    if u < ZERO or u >= ONE:
        raise ValueError(f"random draw must satisfy 0 <= u < 1, got {u}")
    cumulative = ZERO
    for token in sorted(dist):
        cumulative += dist[token]
        if u < cumulative:
            return token
    # With a valid normalized distribution and u < 1 this is unreachable.
    raise RuntimeError(
        f"inverse CDF found no token for u={u}; total mass={cumulative}"
    )


def acceptance_holds(u: Fraction, target_prob: Fraction, draft_prob: Fraction) -> bool:
    """Exact speculative-acceptance predicate.

    Accept a proposed draft token when ``u <= p_target / p_draft``.  The
    division is avoided: with ``q = draft_prob > 0`` the test is exactly
    ``u * q <= p``.  A draft token handed to verification always has
    ``draft_prob > 0`` because draft sampling only returns positive-mass
    tokens (an explicit zero entry can never be selected).
    """
    u = as_fraction(u)
    p = as_fraction(target_prob)
    q = as_fraction(draft_prob)
    if q <= ZERO:
        # Defensive: nothing with zero draft mass can be proposed.  Treat a
        # missing/zero draft probability as "always accept" only if the
        # target also has no mass; callers normally never hit this.
        return p >= ZERO
    return u * q <= p


def positive_residual(
    target_dist: Mapping[int, Fraction],
    draft_dist: Mapping[int, Fraction],
) -> dict[int, Fraction]:
    """Return the positive part ``max(p_target - p_draft, 0)`` per token."""
    residual: dict[int, Fraction] = {}
    tokens = set(target_dist) | set(draft_dist)
    for token in tokens:
        p = as_fraction(target_dist.get(token, ZERO))
        q = as_fraction(draft_dist.get(token, ZERO))
        diff = p - q
        if diff > ZERO:
            residual[int(token)] = diff
    return residual


def residual_mass(residual: Mapping[int, Fraction]) -> Fraction:
    return sum((as_fraction(v) for v in residual.values()), ZERO)


def sample_residual(
    target_dist: Mapping[int, Fraction],
    draft_dist: Mapping[int, Fraction],
    u: Fraction,
) -> tuple[int, dict[int, Fraction], Fraction]:
    """Sample one correction token from the normalized positive residual.

    The residual is sampled in its *unnormalized* form: ``u`` is mapped to
    ``u * Z`` where ``Z = sum max(p-q,0)`` and inverse-CDF is applied to the
    raw residual masses.  Returns ``(token, residual_dict, Z)``.
    """
    residual = positive_residual(target_dist, draft_dist)
    z = residual_mass(residual)
    if z <= ZERO:
        raise ValueError(
            "cannot sample correction from empty positive residual "
            "(a rejection requires q > p for the proposed token, which "
            "forces positive residual mass elsewhere)"
        )
    u = as_fraction(u)
    if u < ZERO or u >= ONE:
        raise ValueError(f"random draw must satisfy 0 <= u < 1, got {u}")
    target_point = u * z
    cumulative = ZERO
    for token in sorted(residual):
        cumulative += residual[token]
        if target_point < cumulative:
            return token, dict(residual), z
    raise RuntimeError(f"residual inverse CDF failed for u={u}, Z={z}")  # pragma: no cover


def fraction_ratio(num: Fraction, den: Fraction) -> Fraction | None:
    """Return ``num/den`` or ``None`` when ``den == 0``."""
    den = as_fraction(den)
    if den == ZERO:
        return None
    return as_fraction(num) / den


def tuple_to_list(seq: Sequence[Any]) -> list[Any]:
    return [tuple_to_list(x) if isinstance(x, tuple) else x for x in seq]
