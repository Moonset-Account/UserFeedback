"""Expression AST: shared inputs, constants, addition and minimum.

Nodes are immutable and may be shared freely (a DAG).  In particular the same
:class:`InputRef` (or the same ``input_id``) may occur several times in one
expression; a refinement read updates that input's interval once and the new
interval is used at every occurrence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Tuple

from .intervals import Interval, add_intervals, min_intervals, to_fraction


class Expr:
    """Base class for numeric expression nodes."""

    # Convenience: ``InputRef("x") + 3`` builds an :class:`Add` node.
    # Comparison operators are deliberately NOT overloaded: Python's built-in
    # ``min``/``max`` would otherwise be hijacked into building queries.
    def __add__(self, other: Any) -> "Add":
        return Add(self, as_expr(other))

    def __radd__(self, other: Any) -> "Add":
        return Add(as_expr(other), self)


@dataclass(frozen=True)
class InputRef(Expr):
    """Reference to a named input operator (the same id may be shared)."""

    input_id: str


@dataclass(frozen=True)
class Const(Expr):
    """Exact rational constant."""

    value: Any

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", to_fraction(self.value))


@dataclass(frozen=True)
class Add(Expr):
    """Binary addition ``left + right`` (use :func:`add` for n-ary)."""

    left: Expr
    right: Expr


@dataclass(frozen=True)
class Min(Expr):
    """Minimum of two or more sub-expressions."""

    items: Tuple[Expr, ...]

    def __post_init__(self) -> None:
        items = tuple(as_expr(item) for item in self.items)
        if len(items) < 2:
            raise ValueError("Min requires at least two operands")
        object.__setattr__(self, "items", items)


@dataclass(frozen=True)
class GreaterThan:
    """The boolean query node ``expr > threshold`` (strict)."""

    expr: Expr
    threshold: Any

    def __post_init__(self) -> None:
        object.__setattr__(self, "expr", as_expr(self.expr))
        object.__setattr__(self, "threshold", to_fraction(self.threshold))


def as_expr(node: Any) -> Expr:
    """Coerce constants (int / str / Fraction) to :class:`Const`."""
    if isinstance(node, Expr):
        return node
    return Const(node)


def input_ref(input_id: str) -> InputRef:
    return InputRef(input_id)


def constant(value: Any) -> Const:
    return Const(value)


def add(*nodes: Any) -> Expr:
    """Build a left-associated n-ary addition."""
    if not nodes:
        raise ValueError("add() requires at least one operand")
    result = as_expr(nodes[0])
    for node in nodes[1:]:
        result = Add(result, as_expr(node))
    return result


def min_expr(*nodes: Any) -> Min:
    """Build an n-ary minimum expression."""
    if len(nodes) < 2:
        raise ValueError("min_expr() requires at least two operands")
    return Min(tuple(as_expr(node) for node in nodes))


def gt(expr: Any, threshold: Any) -> GreaterThan:
    """Build the strict query ``expr > threshold``."""
    return GreaterThan(as_expr(expr), threshold)


def collect_input_ids(node: Any) -> Tuple[str, ...]:
    """Return the distinct input ids referenced by an expression/query.

    Order is first-encounter order; callers that need determinism sort it.
    """
    seen: dict[str, None] = {}
    stack: list[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, InputRef):
            seen.setdefault(current.input_id, None)
        elif isinstance(current, Add):
            stack.append(current.right)
            stack.append(current.left)
        elif isinstance(current, Min):
            stack.extend(current.items)
        elif isinstance(current, GreaterThan):
            stack.append(current.expr)
        elif isinstance(current, Const):
            pass
        elif isinstance(current, Expr):  # pragma: no cover - future nodes
            raise TypeError(f"unsupported expression node: {type(current).__name__}")
    return tuple(seen)


def propagate(expr: Expr, intervals: "dict[str, Interval]") -> Interval:
    """Evaluate the expression's interval enclosure under current intervals.

    A per-pass memo keyed by node identity makes shared DAG nodes O(nodes);
    correctness does not depend on sharing because every ``InputRef`` looks up
    the same current interval by id.
    """
    memo: dict[int, Interval] = {}

    def evaluate(node: Expr) -> Interval:
        key = id(node)
        cached = memo.get(key)
        if cached is not None:
            return cached

        if isinstance(node, InputRef):
            try:
                result = intervals[node.input_id]
            except KeyError as exc:
                raise KeyError(f"no current interval for input {node.input_id!r}") from exc
        elif isinstance(node, Const):
            result = Interval.point(node.value)
        elif isinstance(node, Add):
            result = add_intervals(evaluate(node.left), evaluate(node.right))
        elif isinstance(node, Min):
            result = evaluate(node.items[0])
            for item in node.items[1:]:
                result = min_intervals(result, evaluate(item))
        else:  # pragma: no cover - exhaustive by construction
            raise TypeError(f"unsupported expression node: {type(node).__name__}")

        memo[key] = result
        return result

    return evaluate(expr)
