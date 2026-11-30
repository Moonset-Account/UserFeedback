"""Exact integer rounding used by the exposure model.

All arithmetic is done with :class:`fractions.Fraction`; no floating point
value is ever introduced, so half-way cases are decided exactly.
"""

from __future__ import annotations

from fractions import Fraction

ROUNDING_RULES: tuple[str, ...] = (
    "half_up",      # ties toward +infinity: floor(v + 1/2)
    "half_down",    # ties toward -infinity: ceil(v - 1/2)
    "half_even",    # ties to the nearest even integer
    "floor",        # always toward -infinity
    "ceil",         # always toward +infinity
    "truncate",     # toward zero
)


def round_value(value: Fraction, rule: str) -> int:
    """Round an exact rational to an integer according to ``rule``.

    The tie-breaking semantics are explicitly defined for negative values as
    well (the exposure model can use negative gains or biases).
    """

    if rule not in ROUNDING_RULES:
        raise ValueError(
            f"unknown rounding rule {rule!r}; expected one of {ROUNDING_RULES}"
        )
    if not isinstance(value, Fraction):
        value = Fraction(value)

    n = value.numerator
    d = value.denominator  # always positive for Fraction

    if rule == "floor":
        return n // d
    if rule == "ceil":
        return -((-n) // d)
    if rule == "truncate":
        return n // d if n >= 0 else -((-n) // d)
    if rule == "half_up":
        # floor(n/d + 1/2) == floor((2n + d) / (2d))
        return (2 * n + d) // (2 * d)
    if rule == "half_down":
        # ceil(n/d - 1/2) == -floor((-2n + d) / (2d))
        return -((-2 * n + d) // (2 * d))

    # half_even
    floor_value = n // d
    remainder = n - floor_value * d
    twice_remainder = 2 * remainder
    if twice_remainder < d:
        return floor_value
    if twice_remainder > d:
        return floor_value + 1
    # Exact tie: choose the even neighbour.
    return floor_value if floor_value % 2 == 0 else floor_value + 1


def clamp(value: int, low: int, high: int) -> int:
    """Clamp ``value`` to the inclusive interval ``[low, high]``."""

    if value < low:
        return low
    if value > high:
        return high
    return value
