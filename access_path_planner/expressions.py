"""Expression AST for the predicate language.

The language supports nullable integer columns, integer literals, named
parameters (written ``:name``), comparisons (``=``, ``!=``/``<>``,
``<``, ``<=``, ``>``, ``>=``), ``IS [NOT] NULL`` and the three-valued
logical connectives ``AND`` / ``OR`` / ``NOT``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Union


@dataclass(frozen=True)
class ColumnRef:
    name: str


@dataclass(frozen=True)
class ParamRef:
    name: str


@dataclass(frozen=True)
class Literal:
    value: int


@dataclass(frozen=True)
class NullLiteral:
    """The SQL ``NULL`` literal (only useful as an ``IS NULL`` operand)."""


@dataclass(frozen=True)
class IsNull:
    operand: "Expr"
    negated: bool = False  # True for ``IS NOT NULL``


@dataclass(frozen=True)
class Compare:
    op: str  # one of =, !=, <, <=, >, >=
    left: "Expr"
    right: "Expr"


@dataclass(frozen=True)
class Not:
    operand: "Expr"


@dataclass(frozen=True)
class And:
    left: "Expr"
    right: "Expr"


@dataclass(frozen=True)
class Or:
    left: "Expr"
    right: "Expr"


Expr = Union[
    ColumnRef,
    ParamRef,
    Literal,
    NullLiteral,
    IsNull,
    Compare,
    Not,
    And,
    Or,
]

_VALUE_NODES = (ColumnRef, ParamRef, Literal, NullLiteral)
_PREDICATE_NODES = (IsNull, Compare, Not, And, Or)


def iter_nodes(expr: Expr) -> Iterator[Expr]:
    """Yield every AST node (including ``expr`` itself), depth-first."""
    yield expr
    if isinstance(expr, (IsNull, Not)):
        yield from iter_nodes(expr.operand)
    elif isinstance(expr, (Compare, And, Or)):
        yield from iter_nodes(expr.left)
        yield from iter_nodes(expr.right)


def iter_refs(expr: Expr) -> Iterator[Union[ColumnRef, ParamRef]]:
    for node in iter_nodes(expr):
        if isinstance(node, (ColumnRef, ParamRef)):
            yield node


def has_param(expr: Expr) -> bool:
    return any(isinstance(node, ParamRef) for node in iter_nodes(expr))


def collect_literals(expr: Expr) -> tuple[int, ...]:
    """All integer constants appearing in ``expr`` (deduped, encounter order)."""
    seen: set[int] = set()
    out: list[int] = []
    for node in iter_nodes(expr):
        if isinstance(node, Literal) and node.value not in seen:
            seen.add(node.value)
            out.append(node.value)
    return tuple(out)


def render(expr: Expr) -> str:
    """Render an expression back to readable SQL-like text."""
    if isinstance(expr, ColumnRef):
        return expr.name
    if isinstance(expr, ParamRef):
        return f":{expr.name}"
    if isinstance(expr, Literal):
        return str(expr.value)
    if isinstance(expr, NullLiteral):
        return "NULL"
    if isinstance(expr, IsNull):
        kind = "IS NOT NULL" if expr.negated else "IS NULL"
        return f"{render_value(expr.operand)} {kind}"
    if isinstance(expr, Compare):
        return f"{render_value(expr.left)} {expr.op} {render_value(expr.right)}"
    if isinstance(expr, Not):
        return f"NOT ({render(expr.operand)})"
    if isinstance(expr, And):
        return f"({render(expr.left)} AND {render(expr.right)})"
    if isinstance(expr, Or):
        return f"({render(expr.left)} OR {render(expr.right)})"
    raise TypeError(f"cannot render node {type(expr)!r}")  # pragma: no cover


def render_value(expr: Expr) -> str:
    """Render a value-position operand (parents logic only when needed)."""
    if isinstance(expr, _VALUE_NODES):
        return render(expr)
    return f"({render(expr)})"
