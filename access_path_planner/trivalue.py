"""SQL-style three-valued logic (3VL) primitives.

Truth values are ordered ``FALSE < UNKNOWN < TRUE`` so that ``AND`` is the
minimum and ``OR`` is the maximum.  This matches SQL semantics:

* a comparison involving ``NULL`` evaluates to ``UNKNOWN``;
* ``NOT UNKNOWN`` is ``UNKNOWN``;
* a table ``CHECK`` constraint passes when its condition is ``TRUE`` or
  ``UNKNOWN`` (only ``FALSE`` violates it);
* a partial index stores a row only when its predicate is exactly ``TRUE``
  (``UNKNOWN`` rows are absent).
"""

from __future__ import annotations

from enum import IntEnum


class Tri(IntEnum):
    """The three SQL truth values."""

    FALSE = 0
    UNKNOWN = 1
    TRUE = 2

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"Tri.{self.name}"


def tri_not(value: Tri) -> Tri:
    """Negation in three-valued logic."""
    if value is Tri.TRUE:
        return Tri.FALSE
    if value is Tri.FALSE:
        return Tri.TRUE
    return Tri.UNKNOWN


def tri_and(left: Tri, right: Tri) -> Tri:
    """Conjunction: ``FALSE`` wins; otherwise ``UNKNOWN`` wins over ``TRUE``."""
    return Tri(min(int(left), int(right)))


def tri_or(left: Tri, right: Tri) -> Tri:
    """Disjunction: ``TRUE`` wins; otherwise ``UNKNOWN`` wins over ``FALSE``."""
    return Tri(max(int(left), int(right)))


def is_true(value: Tri) -> bool:
    return value is Tri.TRUE


def is_false(value: Tri) -> bool:
    return value is Tri.FALSE


def is_unknown(value: Tri) -> bool:
    return value is Tri.UNKNOWN
