"""Exact rational closed intervals and interval arithmetic.

All endpoints are :class:`fractions.Fraction` so that boundary cases such as
``threshold == upper endpoint`` are decided exactly, without floating point
rounding.  Only the Python standard library is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Sequence, Union

RationalLike = Union[int, str, Fraction]
"""Anything that can be converted to an exact :class:`Fraction`."""

ZERO = Fraction(0)


def to_fraction(value: RationalLike) -> Fraction:
    """Convert an int / decimal-exact string / Fraction to ``Fraction``.

    Floats are deliberately rejected: their binary approximation would make
    equality-with-endpoint boundary tests unreliable.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # bool is a subclass of int
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty rational literal")
        return Fraction(text)
    if isinstance(value, float):
        raise TypeError(
            "float endpoints/costs are not allowed; use int, a string such as "
            "'1/3', or fractions.Fraction"
        )
    raise TypeError(f"cannot convert {type(value).__name__!r} to Fraction")


@dataclass(frozen=True)
class Interval:
    """A closed rational interval ``[lo, hi]`` with ``lo <= hi``."""

    lo: Any
    hi: Any

    def __post_init__(self) -> None:
        lo = to_fraction(self.lo)
        hi = to_fraction(self.hi)
        if lo > hi:
            raise ValueError(f"invalid closed interval: lower endpoint {lo} > upper {hi}")
        object.__setattr__(self, "lo", lo)
        object.__setattr__(self, "hi", hi)

    @classmethod
    def point(cls, value: RationalLike) -> "Interval":
        """Return the degenerate closed interval ``[v, v]``."""
        v = to_fraction(value)
        return cls(v, v)

    @classmethod
    def coerce(cls, value: Any) -> "Interval":
        """Coerce an ``Interval``, a ``(lo, hi)`` pair or a mapping."""
        if isinstance(value, Interval):
            return value
        if isinstance(value, Mapping):
            return cls(value["lo"], value["hi"])
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            if len(value) != 2:
                raise ValueError(f"interval pair must have exactly two endpoints, got {value!r}")
            return cls(value[0], value[1])
        raise TypeError(f"cannot coerce {type(value).__name__!r} to Interval")

    @property
    def width(self) -> Fraction:
        return self.hi - self.lo

    def contains(self, value: RationalLike) -> bool:
        v = to_fraction(value)
        return self.lo <= v <= self.hi

    def __repr__(self) -> str:
        return f"Interval([{self.lo}, {self.hi}])"


def add_intervals(left: Interval, right: Interval) -> Interval:
    """Exact range of ``x + y`` for ``x in left``, ``y in right``."""
    return Interval(left.lo + right.lo, left.hi + right.hi)


def min_intervals(left: Interval, right: Interval) -> Interval:
    """Exact range of ``min(x, y)`` over the two closed intervals.

    The minimum is smallest at ``(left.lo, right.lo)`` and largest at
    ``(left.hi, right.hi)``, so the image is
    ``[min(lo_l, lo_r), min(hi_l, hi_r)]``.
    """
    return Interval(min(left.lo, right.lo), min(left.hi, right.hi))
