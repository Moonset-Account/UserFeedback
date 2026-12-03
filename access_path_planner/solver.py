"""Exact counterexample search for index combinations.

For a chosen set of indexes ``S`` a plan is *complete* iff there is no
``(row, parameter binding)`` such that

* every table ``CHECK`` is not ``FALSE`` (UNKNOWN is allowed),
* the query predicate is exactly ``TRUE`` (SQL ``WHERE`` semantics), and
* every index predicate in ``S`` is not ``TRUE`` (the row is absent from
  every index in the merge).

The search enumerates the finite domains declared for columns and
parameters.  Pruning is performed with the sound over-approximation in
:mod:`access_path_planner.evaluator`; every leaf is additionally checked
with exact three-valued evaluation before a witness is returned.  The search
is therefore a complete decision procedure for the declared finite domains
(its worst-case cost is the product of domain cardinalities).
"""

from __future__ import annotations

from typing import Optional, Sequence

from .evaluator import ValSet, eval3, possible_tris
from .expressions import (
    ColumnRef,
    ParamRef,
    collect_literals,
    iter_nodes,
    render,
)
from .model import PlannerConfig, Witness
from .trivalue import Tri

# Root truth values that satisfy each side of the counterexample target.
_LEGAL_CHECK = frozenset({Tri.TRUE, Tri.UNKNOWN})   # CHECK passes unless FALSE
_QUERY_MATCH = frozenset({Tri.TRUE})                # WHERE keeps only TRUE
_INDEX_ABSENT = frozenset({Tri.FALSE, Tri.UNKNOWN})  # partial index stores TRUE only


def iter_ordered_integer_values(lo: int, hi: int, priority: Sequence[int] = ()):
    """Yield all integers in ``[lo, hi]`` in boundary/interleaving order.

    Constants mentioned by the predicates (and ``0`` when in range) are
    yielded first because the task's boundary cases (e.g. ``x = 0`` against
    ``x > 0``) are the common witnesses; the order then alternates between
    the two domain ends.  Every integer in the interval is yielded exactly
    once.  The generator is lazy so an early witness never pays for a huge
    domain.
    """
    if lo > hi:
        raise ValueError(f"empty interval [{lo}, {hi}]")
    seen: set[int] = set()
    preferred: list[int] = []

    for value in priority:
        if lo <= value <= hi and value not in seen:
            preferred.append(value)
            seen.add(value)
    if lo <= 0 <= hi and 0 not in seen:
        preferred.append(0)
        seen.add(0)
    for endpoint in (lo, hi):
        if endpoint not in seen:
            preferred.append(endpoint)
            seen.add(endpoint)

    for value in preferred:
        yield value

    left, right = lo, hi
    while left <= right:
        if left not in seen:
            seen.add(left)
            yield left
        if right != left and right not in seen:
            seen.add(right)
            yield right
        left += 1
        right -= 1


def ordered_integer_values(lo: int, hi: int, priority: Sequence[int] = ()) -> list[int]:
    """List version of :func:`iter_ordered_integer_values`."""
    return list(iter_ordered_integer_values(lo, hi, priority))


class CounterexampleSolver:
    """Finds a legal row + binding proving an index combo incomplete."""

    def __init__(self, config: PlannerConfig):
        self.config = config
        self._cache: dict[tuple[str, ...], Optional[Witness]] = {}

    # -- public API -----------------------------------------------------
    def find(self, index_names: Sequence[str]) -> Optional[Witness]:
        """Return a witness for ``index_names`` or ``None`` if complete."""
        key = self.config.canonical_index_names(index_names)
        if key in self._cache:
            return self._cache[key]
        witness = self._search(key)
        self._cache[key] = witness
        return witness

    def is_counterexample(
        self,
        index_names: Sequence[str],
        row: dict[str, Optional[int]],
        parameters: dict[str, int],
    ) -> bool:
        """Exact check that a supplied row/binding is a valid witness."""
        key = self.config.canonical_index_names(index_names)
        return evaluate_evidence(self.config, key, row, parameters)

    # -- search ---------------------------------------------------------
    def _search(self, key: tuple[str, ...]) -> Optional[Witness]:
        config = self.config
        selected = [config.index(name) for name in key]

        check_roots = list(config.checks)
        query_root = config.query
        index_roots = [(idx.name, idx.predicate) for idx in selected]
        all_roots = [*check_roots, query_root, *[pred for _, pred in index_roots]]

        # Variables that actually influence the target constraints.  Columns
        # / parameters never referenced can take any domain value and are
        # filled with a deterministic default when building the witness.
        relevant_columns: set[str] = set()
        relevant_parameters: set[str] = set()
        occurrence: dict[tuple[str, str], int] = {}
        for root in all_roots:
            for node in iter_nodes(root):
                if isinstance(node, ColumnRef):
                    relevant_columns.add(node.name)
                    occurrence[("c", node.name)] = occurrence.get(
                        ("c", node.name), 0
                    ) + 1
                elif isinstance(node, ParamRef):
                    relevant_parameters.add(node.name)
                    occurrence[("p", node.name)] = occurrence.get(
                        ("p", node.name), 0
                    ) + 1

        constants: list[int] = []
        seen_const: set[int] = set()
        for root in all_roots:
            for value in collect_literals(root):
                if value not in seen_const:
                    seen_const.add(value)
                    constants.append(value)

        row_assign: dict[str, Optional[int]] = {}
        param_assign: dict[str, int] = {}

        def abstract_environment() -> tuple[dict[str, ValSet], dict[str, ValSet]]:
            column_values: dict[str, ValSet] = {}
            for column in config.columns:
                if column.name in row_assign:
                    column_values[column.name] = ValSet.singleton(
                        row_assign[column.name]
                    )
                else:
                    column_values[column.name] = ValSet.interval(
                        column.lo, column.hi, column.nullable
                    )
            parameter_values: dict[str, ValSet] = {}
            for parameter in config.parameters:
                if parameter.name in param_assign:
                    parameter_values[parameter.name] = ValSet.singleton(
                        param_assign[parameter.name]
                    )
                else:
                    parameter_values[parameter.name] = ValSet.interval(
                        parameter.lo, parameter.hi, False
                    )
            return column_values, parameter_values

        def root_is_assigned(root: Expr) -> bool:
            for node in iter_nodes(root):
                if isinstance(node, ColumnRef) and node.name not in row_assign:
                    return False
                if isinstance(node, ParamRef) and node.name not in param_assign:
                    return False
            return True

        def feasible() -> bool:
            column_values, parameter_values = abstract_environment()
            for check in check_roots:
                if root_is_assigned(check):
                    # Fast exact path for roots touching only assigned vars.
                    if eval3(check, row_assign, param_assign) is Tri.FALSE:
                        return False
                else:
                    possible = possible_tris(check, column_values, parameter_values)
                    if not (possible & _LEGAL_CHECK):
                        return False
            if root_is_assigned(query_root):
                if eval3(query_root, row_assign, param_assign) is not Tri.TRUE:
                    return False
            else:
                query_possible = possible_tris(
                    query_root, column_values, parameter_values
                )
                if Tri.TRUE not in query_possible:
                    return False
            for _, predicate in index_roots:
                if root_is_assigned(predicate):
                    if eval3(predicate, row_assign, param_assign) is Tri.TRUE:
                        return False
                else:
                    possible = possible_tris(
                        predicate, column_values, parameter_values
                    )
                    if not (possible & _INDEX_ABSENT):
                        return False
            return True

        def choose_variable() -> Optional[tuple[str, str]]:
            candidates: list[tuple[str, str]] = []
            for name in relevant_columns:
                if name not in row_assign:
                    candidates.append(("c", name))
            for name in relevant_parameters:
                if name not in param_assign:
                    candidates.append(("p", name))
            if not candidates:
                return None

            def sort_key(variable: tuple[str, str]) -> tuple[int, int, str]:
                kind, name = variable
                score = occurrence.get(variable, 0)
                if kind == "c":
                    cardinality = config.column(name).cardinality
                else:
                    cardinality = config.parameter(name).cardinality
                # Most constrained first (more root references), then smaller
                # domain first, then name for deterministic behaviour.
                return (-score, cardinality, f"{kind}:{name}")

            return min(candidates, key=sort_key)

        def iter_values(variable: tuple[str, str]):
            kind, name = variable
            if kind == "c":
                column = config.column(name)
                if column.nullable:
                    yield None
                yield from iter_ordered_integer_values(
                    column.lo, column.hi, constants
                )
            else:
                parameter = config.parameter(name)
                yield from iter_ordered_integer_values(
                    parameter.lo, parameter.hi, constants
                )

        def build_witness() -> Optional[Witness]:
            # Fill irrelevant columns/parameters with valid default values.
            full_row: dict[str, Optional[int]] = {}
            for column in config.columns:
                if column.name in row_assign:
                    full_row[column.name] = row_assign[column.name]
                elif column.nullable:
                    full_row[column.name] = None
                else:
                    full_row[column.name] = column.lo
            full_params: dict[str, int] = {}
            for parameter in config.parameters:
                if parameter.name in param_assign:
                    full_params[parameter.name] = param_assign[parameter.name]
                else:
                    full_params[parameter.name] = parameter.lo

            if not evaluate_evidence(config, key, full_row, full_params):
                return None

            check_results = tuple(
                (render(check), eval3(check, full_row, full_params))
                for check in check_roots
            )
            query_truth = eval3(query_root, full_row, full_params)
            index_truth = {
                name: eval3(predicate, full_row, full_params)
                for name, predicate in index_roots
            }
            return Witness(
                row=full_row,
                parameters=full_params,
                query_truth=query_truth,
                check_truth=check_results,
                index_truth=index_truth,
            )

        def dfs() -> Optional[Witness]:
            if not feasible():
                return None
            variable = choose_variable()
            if variable is None:
                return build_witness()
            kind, name = variable
            for value in iter_values(variable):
                if kind == "c":
                    row_assign[name] = value  # type: ignore[assignment]
                else:
                    param_assign[name] = value  # type: ignore[assignment]
                witness = dfs()
                if witness is not None:
                    return witness
                if kind == "c":
                    del row_assign[name]
                else:
                    del param_assign[name]
            return None

        return dfs()


def row_in_domain(config: PlannerConfig, row: dict[str, Optional[int]]) -> bool:
    for column in config.columns:
        if column.name not in row:
            return False
        value = row[column.name]
        if value is None:
            if not column.nullable:
                return False
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if not (column.lo <= value <= column.hi):
            return False
    return True


def parameters_in_domain(
    config: PlannerConfig, parameters: dict[str, int]
) -> bool:
    for parameter in config.parameters:
        if parameter.name not in parameters:
            return False
        value = parameters[parameter.name]
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if not (parameter.lo <= value <= parameter.hi):
            return False
    return True


def evaluate_evidence(
    config: PlannerConfig,
    index_names: Sequence[str],
    row: dict[str, Optional[int]],
    parameters: dict[str, int],
) -> bool:
    """Return ``True`` iff ``(row, parameters)`` is a genuine gap witness.

    Checks the declared domains, legality under all ``CHECK`` constraints
    (UNKNOWN is legal), query match (must be TRUE), and absence from every
    selected partial index (predicate must be FALSE or UNKNOWN).
    """
    key = config.canonical_index_names(index_names)
    if not row_in_domain(config, row):
        return False
    if not parameters_in_domain(config, parameters):
        return False

    for check in config.checks:
        if eval3(check, row, parameters) is Tri.FALSE:
            return False

    if eval3(config.query, row, parameters) is not Tri.TRUE:
        return False

    for name in key:
        index = config.index(name)
        if eval3(index.predicate, row, parameters) is Tri.TRUE:
            return False
    return True
