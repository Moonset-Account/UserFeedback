"""Type algebra for the database-extension overload resolver.

The type universe is a small immutable algebra:

* :class:`Scalar` -- a built-in / named concrete type (``int``, ``text`` ...);
* :class:`Array`  -- array construction, rendered as ``elem[]`` and nested
  freely (``int[][]``);
* :class:`Var`    -- a signature type variable (``T``), never present in a
  conversion graph.

All types are frozen value objects so they can be used as dict keys and in
sets.  :func:`parse_type` accepts the compact string syntax used by the
synthetic fixtures and tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


class Type:
    """Base class for every type in the resolver's type algebra."""

    __slots__ = ()


@dataclass(frozen=True)
class Scalar(Type):
    """A named scalar type, e.g. ``int`` or ``text``."""

    name: str

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class Array(Type):
    """Array constructor ``Array(elem)``, printed as ``elem[]``."""

    elem: Type

    def __str__(self) -> str:
        return f"{self.elem}[]"


@dataclass(frozen=True)
class Var(Type):
    """A type variable occurring in a function signature."""

    name: str

    def __str__(self) -> str:
        return self.name


def parse_type(text: str, variable_names: tuple[str, ...] | set[str] | frozenset[str] = ()) -> Type:
    """Parse a compact type string.

    Examples: ``"int"`` -> ``Scalar("int")``, ``"int[]"`` ->
    ``Array(Scalar("int"))``, ``"int[][]"`` -> nested arrays, and ``"T"``
    is parsed as :class:`Var` when ``"T"`` is listed in ``variable_names``
    (otherwise it is treated as a scalar named ``T``).
    """
    raw = text.strip()
    if not raw:
        raise ValueError("cannot parse an empty type string")

    depth = 0
    head = raw
    while head.endswith("[]"):
        depth += 1
        head = head[:-2].strip()
    if not head:
        raise ValueError(f"invalid array type string: {text!r}")
    if not all(ch.isalnum() or ch == "_" for ch in head):
        raise ValueError(f"unsupported type token in {text!r}; expected an identifier")

    variables = set(variable_names)
    base: Type = Var(head) if head in variables else Scalar(head)
    for _ in range(depth):
        base = Array(base)
    return base


def type_key(t: Type | None) -> str:
    """Canonical string key used in fingerprints and diagnostics."""
    if t is None:
        return "<null>"
    return str(t)


def type_vars(t: Type) -> tuple[str, ...]:
    """Return the type-variable names occurring in ``t`` (order of visit)."""
    if isinstance(t, Var):
        return (t.name,)
    if isinstance(t, Array):
        return type_vars(t.elem)
    return ()


def substitute(t: Type, mapping: Mapping[str, Type]) -> Type:
    """Replace every :class:`Var` in ``t`` according to ``mapping``."""
    if isinstance(t, Var):
        return mapping.get(t.name, t)
    if isinstance(t, Array):
        return Array(substitute(t.elem, mapping))
    return t


def is_concrete(t: Type) -> bool:
    """True when ``t`` contains no type variable."""
    return not type_vars(t)


def array_depth(t: Type) -> int:
    """Number of nested :class:`Array` constructors wrapping ``t``."""
    depth = 0
    cur = t
    while isinstance(cur, Array):
        depth += 1
        cur = cur.elem
    return depth
