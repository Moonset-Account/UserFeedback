"""Evaluation of predicate ASTs.

Two evaluation modes are provided:

* :func:`eval3` evaluates a predicate on one concrete row/parameter binding
  and returns a :class:`~access_path_planner.trivalue.Tri`.
* :func:`possible_tris` performs an abstract interpretation over finite
  integer domains.  It returns the set of truth values the node *may* take
  over all completions consistent with the current partial assignment.  The
  result is an over-approximation (shared variables are correlated only at
  full assignment), which makes pruning sound: a root whose allowed truth
  values do not intersect the possible set cannot be satisfied by any
  completion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Union

from .expressions import (
    And,
    ColumnRef,
    Compare,
    Expr,
    IsNull,
    Literal,
    Not,
    NullLiteral,
    Or,
    ParamRef,
)
from .trivalue import Tri, tri_and, tri_not, tri_or

Row = Mapping[str, Optional[int]]
Parameters = Mapping[str, Optional[int]]

_COMPARISONS = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


class EvaluationError(ValueError):
    """Raised when an expression cannot be evaluated on the given environment."""


def eval_value(node: Expr, row: Row, parameters: Parameters) -> Optional[int]:
    """Evaluate a value-position node to an integer or ``None`` (SQL NULL)."""
    if isinstance(node, ColumnRef):
        if node.name not in row:
            raise EvaluationError(f"no column {node.name!r} in row")
        return row[node.name]
    if isinstance(node, ParamRef):
        if node.name not in parameters:
            raise EvaluationError(f"no parameter {node.name!r} in binding")
        return parameters[node.name]
    if isinstance(node, Literal):
        return node.value
    if isinstance(node, NullLiteral):
        return None
    raise EvaluationError(f"{type(node).__name__} is not a value expression")


def eval3(node: Expr, row: Row, parameters: Parameters) -> Tri:
    """Evaluate a predicate under SQL three-valued logic."""
    if isinstance(node, IsNull):
        value = eval_value(node.operand, row, parameters)
        is_null = value is None
        if node.negated:
            return Tri.FALSE if is_null else Tri.TRUE
        return Tri.TRUE if is_null else Tri.FALSE

    if isinstance(node, Compare):
        left = eval_value(node.left, row, parameters)
        right = eval_value(node.right, row, parameters)
        if left is None or right is None:
            return Tri.UNKNOWN
        try:
            result = _COMPARISONS[node.op](left, right)
        except KeyError as exc:  # pragma: no cover - parser normalizes ops
            raise EvaluationError(f"unsupported comparison operator {node.op!r}") from exc
        return Tri.TRUE if result else Tri.FALSE

    if isinstance(node, Not):
        return tri_not(eval3(node.operand, row, parameters))

    if isinstance(node, And):
        return tri_and(
            eval3(node.left, row, parameters),
            eval3(node.right, row, parameters),
        )

    if isinstance(node, Or):
        return tri_or(
            eval3(node.left, row, parameters),
            eval3(node.right, row, parameters),
        )

    raise EvaluationError(f"{type(node).__name__} is not a predicate")  # pragma: no cover


# ---------------------------------------------------------------------------
# Abstract interpretation over finite integer domains
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ValSet:
    """Abstract set of values: ``{None}`` optionally plus integer interval."""

    lo: Optional[int]  # inclusive lower bound of non-null values; None if none
    hi: Optional[int]  # inclusive upper bound
    has_null: bool

    @staticmethod
    def singleton(value: Optional[int]) -> "ValSet":
        if value is None:
            return ValSet(None, None, True)
        return ValSet(value, value, False)

    @staticmethod
    def interval(lo: int, hi: int, nullable: bool) -> "ValSet":
        if lo > hi:
            raise ValueError(f"empty interval [{lo}, {hi}]")
        return ValSet(lo, hi, nullable)

    @property
    def integer_count(self) -> int:
        if self.lo is None or self.hi is None:
            return 0
        return self.hi - self.lo + 1


def value_possible(
    node: Expr,
    column_values: Mapping[str, ValSet],
    parameter_values: Mapping[str, ValSet],
) -> ValSet:
    if isinstance(node, ColumnRef):
        if node.name not in column_values:
            raise EvaluationError(f"no abstract domain for column {node.name!r}")
        return column_values[node.name]
    if isinstance(node, ParamRef):
        if node.name not in parameter_values:
            raise EvaluationError(f"no abstract domain for parameter {node.name!r}")
        return parameter_values[node.name]
    if isinstance(node, Literal):
        return ValSet.singleton(node.value)
    if isinstance(node, NullLiteral):
        return ValSet.singleton(None)
    raise EvaluationError(f"{type(node).__name__} is not a value expression")


def _comparison_bool_possible(op: str, a: ValSet, b: ValSet, want: bool) -> bool:
    """Whether some non-null pair (u in A, v in B) satisfies ``op(u,v)==want``."""
    if a.lo is None or a.hi is None or b.lo is None or b.hi is None:
        return False
    alo, ahi, blo, bhi = a.lo, a.hi, b.lo, b.hi

    if op == "=":
        true_possible = max(alo, blo) <= min(ahi, bhi)  # intervals overlap
        false_possible = not (alo == ahi and blo == bhi and alo == blo)
    elif op == "!=":
        true_possible = not (alo == ahi and blo == bhi and alo == blo)
        false_possible = max(alo, blo) <= min(ahi, bhi)
    elif op == "<":
        true_possible = alo < bhi
        false_possible = ahi >= blo
    elif op == "<=":
        true_possible = alo <= bhi
        false_possible = ahi > blo
    elif op == ">":
        true_possible = ahi > blo
        false_possible = alo <= bhi
    elif op == ">=":
        true_possible = ahi >= blo
        false_possible = alo < bhi
    else:  # pragma: no cover
        raise EvaluationError(f"unsupported comparison operator {op!r}")

    return true_possible if want else false_possible


def compare_possible_tris(op: str, left: ValSet, right: ValSet) -> frozenset[Tri]:
    possible: set[Tri] = set()
    if left.has_null or right.has_null:
        possible.add(Tri.UNKNOWN)
    if _comparison_bool_possible(op, left, right, True):
        possible.add(Tri.TRUE)
    if _comparison_bool_possible(op, left, right, False):
        possible.add(Tri.FALSE)
    return frozenset(possible)


def possible_tris(
    node: Expr,
    column_values: Mapping[str, ValSet],
    parameter_values: Mapping[str, ValSet],
) -> frozenset[Tri]:
    """Over-approximate the truth values ``node`` can evaluate to."""
    if isinstance(node, Compare):
        left = value_possible(node.left, column_values, parameter_values)
        right = value_possible(node.right, column_values, parameter_values)
        return compare_possible_tris(node.op, left, right)

    if isinstance(node, IsNull):
        value = value_possible(node.operand, column_values, parameter_values)
        result: set[Tri] = set()
        if value.has_null:
            result.add(Tri.FALSE if node.negated else Tri.TRUE)
        if value.lo is not None:  # at least one concrete non-null integer
            result.add(Tri.TRUE if node.negated else Tri.FALSE)
        return frozenset(result)

    if isinstance(node, Not):
        return frozenset(tri_not(t) for t in possible_tris(
            node.operand, column_values, parameter_values
        ))

    if isinstance(node, And):
        left_set = possible_tris(node.left, column_values, parameter_values)
        right_set = possible_tris(node.right, column_values, parameter_values)
        return frozenset(tri_and(a, b) for a in left_set for b in right_set)

    if isinstance(node, Or):
        left_set = possible_tris(node.left, column_values, parameter_values)
        right_set = possible_tris(node.right, column_values, parameter_values)
        return frozenset(tri_or(a, b) for a in left_set for b in right_set)

    raise EvaluationError(
        f"{type(node).__name__} is a value node, not a predicate; "
        "possible_tris expects a predicate"
    )
