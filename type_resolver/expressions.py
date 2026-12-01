"""Expression tree nodes for parameterized database queries.

An expression is one of:

* :class:`Placeholder` -- a query parameter (``?p`` / ``$1``).  A placeholder
  name identifies ONE source type across the whole query; that type is either
  pinned by ``source_type`` / ``candidates`` or chosen by the global resolver
  from the type system's candidate universe.
* :class:`TypedLiteral` -- a literal whose type is known (``1:int``).
* :class:`NullLiteral` -- a typeless ``NULL``; its type is deferred to the
  expected parameter / outer-return context.
* :class:`Call` -- a nested function call ``name(arg, ...)`` whose overload
  is selected by the resolver.

Nodes are frozen value objects; :func:`call`, :func:`literal` and
:data:`NULL` are small constructors that accept plain Python tuples.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

from .errors import QueryShapeError
from .types import Type


@dataclass(frozen=True)
class Expr:
    """Base class for expression nodes."""

    __slots__ = ()


@dataclass(frozen=True)
class Placeholder(Expr):
    """A named query parameter placeholder.

    ``source_type`` pins the placeholder's single source type.  When it is
    ``None`` and ``candidates`` is empty, the resolver chooses the source
    type from the :class:`~type_resolver.resolver.TypeSystem` universe.
    """

    name: str
    source_type: Type | None = None
    candidates: tuple[Type, ...] | None = None

    def __post_init__(self) -> None:
        if self.candidates is not None:
            object.__setattr__(self, "candidates", tuple(self.candidates))
        if not self.name:
            raise QueryShapeError("placeholder name must be non-empty")


@dataclass(frozen=True)
class TypedLiteral(Expr):
    """A literal with a concrete known type (value is kept for reporting)."""

    value: Any
    type: Type


@dataclass(frozen=True)
class NullLiteral(Expr):
    """A typeless SQL ``NULL`` literal; type is decided by context."""


@dataclass(frozen=True)
class Call(Expr):
    """A function call node referencing an overload set by ``func`` name."""

    func: str
    args: tuple[Expr, ...] = field(default=())
    node_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.args, list):
            object.__setattr__(self, "args", tuple(self.args))
        if not self.func:
            raise QueryShapeError("call function name must be non-empty")


def call(func: str, *args: Expr, node_id: str | None = None) -> Call:
    """Construct a :class:`Call` from positional argument expressions."""
    return Call(func, tuple(args), node_id=node_id)


def literal(value: Any, typ: Type) -> TypedLiteral:
    """Construct a typed literal."""
    return TypedLiteral(value, typ)


#: Shared typeless null node.
NULL = NullLiteral()


def walk(expr: Expr) -> Iterator[Expr]:
    """Yield ``expr`` and every descendant expression in preorder."""
    yield expr
    if isinstance(expr, Call):
        for arg in expr.args:
            yield from walk(arg)


def collect_placeholders(root: Expr) -> dict[str, Placeholder]:
    """Collect placeholders by name.

    The same name may occur multiple times (the whole point of the global
    consistency rule).  If two nodes with the same name declare different
    pinned ``source_type`` / candidate sets, the query is malformed and
    :class:`QueryShapeError` is raised.
    """
    found: dict[str, Placeholder] = {}
    for node in walk(root):
        if not isinstance(node, Placeholder):
            continue
        existing = found.get(node.name)
        if existing is None:
            found[node.name] = node
            continue
        if (existing.source_type != node.source_type
                or existing.candidates != node.candidates):
            raise QueryShapeError(
                "placeholder %r is declared with conflicting type hints: "
                "%r vs %r"
                % (node.name, existing, node)
            )
    return found


def iter_call_occurrences(root: Expr) -> Iterator[tuple[str, Call]]:
    """Yield ``(occurrence_key, call)`` for every call in the tree.

    Keys are stable path strings: the root call is ``"root"``; the call in
    argument ``i`` of key ``k`` is ``f"{k}.arg{i}"``.  Each syntactic
    occurrence gets its own key even if the same Python object is reused.
    """

    def _walk(expr: Expr, key: str) -> Iterator[tuple[str, Call]]:
        if isinstance(expr, Call):
            yield key, expr
            for i, arg in enumerate(expr.args):
                yield from _walk(arg, f"{key}.arg{i}")

    if isinstance(root, Call):
        yield from _walk(root, "root")
    # A non-call root cannot contain calls because only Call has children.
