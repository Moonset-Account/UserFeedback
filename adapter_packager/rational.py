"""Exact rational value type used by the packager.

Every rank, basis and coefficient decision in this package is made over the
field of rationals.  Adapter coefficients and factor entries arrive as
``int``, decimal strings, ``"p/q"`` strings, ``fractions.Fraction`` or
``Rational``; they are normalised once and never pass through floating point.
"""

from __future__ import annotations

import fractions
from decimal import Decimal, InvalidOperation
from typing import Union

NumberLike = Union["Rational", int, str, fractions.Fraction, Decimal]


def _parse(text: str) -> fractions.Fraction:
    stripped = text.strip()
    if not stripped:
        raise ValueError("empty numeric literal")
    try:
        if "/" in stripped:
            return fractions.Fraction(stripped)
        return fractions.Fraction(Decimal(stripped))
    except (ValueError, ZeroDivisionError, InvalidOperation) as exc:
        raise ValueError(f"invalid rational literal {text!r}") from exc


def to_fraction(value: NumberLike) -> fractions.Fraction:
    """Normalise any accepted numeric input to an exact ``Fraction``."""
    if isinstance(value, fractions.Fraction):
        return value
    if isinstance(value, Rational):
        return value._value
    if isinstance(value, bool):
        return fractions.Fraction(int(value))
    if isinstance(value, int):
        return fractions.Fraction(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"non-finite numeric literal {value!r}")
        return fractions.Fraction(value)
    if isinstance(value, str):
        return _parse(value)
    raise TypeError(f"cannot interpret {type(value)!r} as a rational")


class Rational:
    """Immutable exact rational number with a lossless text form."""

    __slots__ = ("_value",)

    def __init__(self, value: NumberLike = 0) -> None:
        object.__setattr__(self, "_value", to_fraction(value))

    # -- arithmetic --------------------------------------------------------
    def __add__(self, other: NumberLike) -> "Rational":
        return Rational(self._value + to_fraction(other))

    __radd__ = __add__

    def __sub__(self, other: NumberLike) -> "Rational":
        return Rational(self._value - to_fraction(other))

    def __rsub__(self, other: NumberLike) -> "Rational":
        return Rational(to_fraction(other) - self._value)

    def __mul__(self, other: NumberLike) -> "Rational":
        return Rational(self._value * to_fraction(other))

    __rmul__ = __mul__

    def __truediv__(self, other: NumberLike) -> "Rational":
        return Rational(self._value / to_fraction(other))

    def __rtruediv__(self, other: NumberLike) -> "Rational":
        return Rational(to_fraction(other) / self._value)

    def __neg__(self) -> "Rational":
        return Rational(-self._value)

    def __abs__(self) -> "Rational":
        return Rational(abs(self._value))

    # -- comparison --------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Rational):
            return self._value == other._value
        try:
            return self._value == to_fraction(other)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return NotImplemented

    def __hash__(self) -> int:
        return hash(self._value)

    def __lt__(self, other: NumberLike) -> bool:
        return self._value < to_fraction(other)

    def __le__(self, other: NumberLike) -> bool:
        return self._value <= to_fraction(other)

    def __gt__(self, other: NumberLike) -> bool:
        return self._value > to_fraction(other)

    def __ge__(self, other: NumberLike) -> bool:
        return self._value >= to_fraction(other)

    # -- accessors ---------------------------------------------------------
    def is_zero(self) -> bool:
        return self._value == 0

    @property
    def numerator(self) -> int:
        return self._value.numerator

    @property
    def denominator(self) -> int:
        return self._value.denominator

    def fraction(self) -> fractions.Fraction:
        return self._value

    def to_json(self) -> str:
        """Canonical text: ``"5"`` for integers, else ``"p/q"``."""
        if self._value.denominator == 1:
            return str(self._value.numerator)
        return f"{self._value.numerator}/{self._value.denominator}"

    def __repr__(self) -> str:
        return f"Rational({self.to_json()})"

    def __str__(self) -> str:
        return self.to_json()
