"""Compilation of public markers into bounded integer linear inequalities.

Every constraint is represented as a single ``<=`` row

    ``sum_i coeffs[i] * x_i <= rhs``

with integer coefficients and right-hand side.  Half-open interval markers
produce two rows (the exclusive upper bound is converted to an inclusive
``upper - 1`` because the template coordinates and weighted sums are
integers).

A squared-distance comparison is also linear in ``x`` because the quadratic
``x_i**2`` terms cancel when subtracting the two distances to fixed centers:

    ||x - A||^2 - ||x - B||^2
        = sum_i 2*(B_i - A_i)*x_i + sum_i (A_i^2 - B_i^2).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .model import DistanceMarker, IntervalMarker, Marker


@dataclass(frozen=True)
class LeRow:
    """An integer linear inequality ``sum(coeffs_i * x_i) <= rhs``."""

    coeffs: tuple[int, ...]
    rhs: int
    marker: int = -1

    def holds(self, x: Sequence[int]) -> bool:
        return sum(c * v for c, v in zip(self.coeffs, x)) <= self.rhs

    def expression(self, x: Sequence[int]) -> int:
        return sum(c * v for c, v in zip(self.coeffs, x))

    def __str__(self) -> str:
        from .model import _format_linear

        return f"{_format_linear(self.coeffs)} <= {self.rhs}"


def _interval_rows(marker: IntervalMarker, n: int, marker_index: int) -> tuple[LeRow, ...]:
    w = marker.weights
    # lower <= W.x  <=>  -W.x <= -lower
    row_ge = LeRow(coeffs=tuple(-c for c in w), rhs=-marker.lower, marker=marker_index)
    # W.x < upper, with integer W.x and integer upper  <=>  W.x <= upper - 1
    row_lt = LeRow(coeffs=tuple(w), rhs=marker.upper - 1, marker=marker_index)
    return (row_ge, row_lt)


def _distance_rows(marker: DistanceMarker, n: int, marker_index: int) -> tuple[LeRow, ...]:
    a = marker.center_a
    b = marker.center_b
    # F(x) = ||x-A||^2 - ||x-B||^2 = q.x + K
    q = tuple(2 * (b[i] - a[i]) for i in range(n))
    k = sum(a[i] * a[i] - b[i] * b[i] for i in range(n))
    relation = marker.relation

    # F < 0  (integer F)  <=>  q.x + K <= -1  <=>  q.x <= -1 - K
    if relation == "lt":
        return (LeRow(coeffs=q, rhs=-1 - k, marker=marker_index),)
    # F <= 0  <=>  q.x <= -K
    if relation == "le":
        return (LeRow(coeffs=q, rhs=-k, marker=marker_index),)
    # F = 0  <=>  q.x <= -K  and  -q.x <= K
    if relation == "eq":
        return (
            LeRow(coeffs=q, rhs=-k, marker=marker_index),
            LeRow(coeffs=tuple(-c for c in q), rhs=k, marker=marker_index),
        )
    # F >= 0  <=>  -q.x <= K
    if relation == "ge":
        return (LeRow(coeffs=tuple(-c for c in q), rhs=k, marker=marker_index),)
    # F > 0 (integer)  <=>  F >= 1  <=>  -q.x - K <= -1  <=>  -q.x <= K - 1
    if relation == "gt":
        return (LeRow(coeffs=tuple(-c for c in q), rhs=k - 1, marker=marker_index),)
    raise ValueError(f"unhandled distance relation {relation!r}")  # pragma: no cover


def compile_marker(marker: Marker, n: int, marker_index: int) -> tuple[LeRow, ...]:
    """Compile one marker into one or more :class:`LeRow` constraints."""
    if isinstance(marker, IntervalMarker):
        return _interval_rows(marker, n, marker_index)
    if isinstance(marker, DistanceMarker):
        return _distance_rows(marker, n, marker_index)
    raise TypeError(f"unknown marker type {type(marker)!r}")
