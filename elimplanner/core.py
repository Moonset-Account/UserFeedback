"""Sparse-factor elimination planning engine.

A factor is a sparse key/value table over a finite set of variables.
Assignments that are not present are zero.  A query keeps some variables;
all other variables that occur in a factor are eliminated by multiplying the
current factors that contain the variable and then summing over the variable.

All arithmetic is performed on the truly non-zero combinations produced by
joining the involved factor tables.  A summed entry whose value is zero is
removed immediately (the sparse tables never store zeros).

Cost and memory model (see README):

* ``joined_rows`` of a step is the number of non-zero rows of the full product
  of every table merged in that step -- every one of those rows is a non-zero
  product-stream combination that participates in the multiplication.
* ``peak_rows`` of a step is ``sum(input_rows) + result_rows + 1``: the rows of
  all input tables and of the new result table are alive at the same time, and
  one extra staging row is charged for the product stream.
* The plan's total cost is the sum of ``joined_rows`` over all steps and its
  peak memory is the maximum of ``peak_rows`` over all steps.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite
from typing import Iterable, Mapping, Sequence

Number = int | float | Fraction
FactorInput = Mapping[str, "Factor"] | Sequence["Factor"]
Key = tuple[object, ...]
Cluster = tuple[frozenset[str], "Factor"]

MAX_ELIMINABLE = 8


class FactorError(ValueError):
    """Raised for malformed factors, domains, queries or factor collections."""


class InfeasibleBudget(FactorError):
    """Raised when no elimination order respects the requested peak budget."""


def _is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return isfinite(value)
    return isinstance(value, (int, Fraction))


@dataclass
class Factor:
    """A sparse factor table.

    ``scope`` lists the variables the factor depends on; the engine reorders
    it to the canonical order implied by the caller's ``domains`` mapping.
    ``entries`` maps an assignment tuple (in ``scope`` order) to a non-zero
    number.  Missing tuples are implicitly zero and stored zeros are rejected.
    An empty scope denotes a scalar constant.
    """

    scope: tuple[str, ...]
    entries: dict[Key, Number]

    def __post_init__(self) -> None:
        try:
            scope = tuple(self.scope)
        except TypeError as exc:  # pragma: no cover - defensive
            raise FactorError("factor scope must be a sequence of names") from exc
        if not all(isinstance(v, str) and v for v in scope):
            raise FactorError("variable names must be non-empty strings")
        if len(set(scope)) != len(scope):
            raise FactorError(f"duplicate variable in scope {scope!r}")
        copied: dict[Key, Number] = {}
        for raw_key, value in dict(self.entries).items():
            key = tuple(raw_key) if isinstance(raw_key, list) else raw_key
            if not isinstance(key, tuple):
                raise FactorError(
                    f"factor entries must be keyed by tuples, got {raw_key!r}"
                )
            if len(key) != len(scope):
                raise FactorError(
                    f"entry key length {len(key)} does not match scope {scope!r}"
                )
            if not _is_number(value):
                raise FactorError(
                    f"entry value must be a finite real number, got {value!r}"
                )
            if value == 0:
                raise FactorError("sparse factor tables must not store zero entries")
            if key in copied:
                raise FactorError(f"duplicate entry for assignment {key!r}")
            copied[key] = value
        if not scope and len(copied) > 1:
            raise FactorError("a scalar factor has at most one entry, keyed by ()")
        self.scope = scope
        self.entries = copied

    def rows(self) -> int:
        """Number of stored non-zero rows (the support size)."""

        return len(self.entries)


def dense_factor(scope: Sequence[str], table: Mapping[Key, Number]) -> Factor:
    """Build a factor from a possibly dense table, dropping zero entries."""

    scope = tuple(scope)
    kept = {tuple(key): value for key, value in table.items()}
    kept = {key: value for key, value in kept.items() if value != 0}
    return Factor(scope, kept)


def _validate_domains(
    domains: Mapping[str, Iterable[object]],
) -> dict[str, tuple[object, ...]]:
    if not isinstance(domains, Mapping):
        raise FactorError("domains must be a mapping of variable names to values")
    if not domains:
        raise FactorError("domains must define at least one variable")
    normalised: dict[str, tuple[object, ...]] = {}
    for var, values in domains.items():
        if not isinstance(var, str) or not var:
            raise FactorError("domain variable names must be non-empty strings")
        if isinstance(values, (str, bytes)):
            raise FactorError(f"domain of {var!r} must be a sequence of values")
        try:
            values = tuple(values)
        except TypeError as exc:
            raise FactorError(f"domain of {var!r} must be a sequence of values") from exc
        if not values:
            raise FactorError(f"domain of {var!r} must be non-empty")
        if len(set(values)) != len(values):
            raise FactorError(f"domain of {var!r} contains duplicate values")
        normalised[var] = values
    return normalised


def _canonical_scope(
    names: Iterable[str], domains: Mapping[str, tuple[object, ...]]
) -> tuple[str, ...]:
    wanted = set(names)
    return tuple(v for v in domains if v in wanted)


def _reorder_factor(
    factor: Factor, domains: Mapping[str, tuple[object, ...]]
) -> Factor:
    canonical = _canonical_scope(factor.scope, domains)
    if canonical == factor.scope:
        return Factor(factor.scope, dict(factor.entries))
    positions = {v: i for i, v in enumerate(factor.scope)}
    entries = {
        tuple(key[positions[v]] for v in canonical): value
        for key, value in factor.entries.items()
    }
    return Factor(canonical, entries)


def _prepare_factors(
    factors: FactorInput, domains: Mapping[str, tuple[object, ...]]
) -> dict[str, Factor]:
    if isinstance(factors, Mapping):
        labelled = list(factors.items())
    else:
        if isinstance(factors, (str, bytes)):
            raise FactorError("factors must be a mapping or a sequence of Factor")
        try:
            labelled = [(f"f{i}", factor) for i, factor in enumerate(factors)]
        except TypeError as exc:
            raise FactorError(
                "factors must be a mapping or a sequence of Factor"
            ) from exc
    if not labelled:
        raise FactorError("at least one factor is required")
    allowed = {var: set(values) for var, values in domains.items()}
    prepared: dict[str, Factor] = {}
    for label, factor in labelled:
        if not isinstance(label, str) or not label:
            raise FactorError("factor labels must be non-empty strings")
        if label in prepared:
            raise FactorError(f"duplicate factor label {label!r}")
        if not isinstance(factor, Factor):
            raise FactorError(f"factor {label!r} must be a Factor instance")
        unknown = [v for v in factor.scope if v not in domains]
        if unknown:
            raise FactorError(f"factor {label!r} uses unknown variables {unknown!r}")
        for key in factor.entries:
            for var, val in zip(factor.scope, key):
                if val not in allowed[var]:
                    raise FactorError(
                        f"factor {label!r} uses value {val!r} outside the "
                        f"domain of {var!r}"
                    )
        prepared[label] = _reorder_factor(factor, domains)
    return prepared


def _normalise_query(
    query: Iterable[str], domains: Mapping[str, tuple[object, ...]]
) -> tuple[str, ...]:
    if isinstance(query, (str, bytes)):
        raise FactorError("query must be a sequence of variable names")
    try:
        names = list(query)
    except TypeError as exc:
        raise FactorError("query must be a sequence of variable names") from exc
    if not all(isinstance(v, str) and v for v in names):
        raise FactorError("query variable names must be non-empty strings")
    if len(set(names)) != len(names):
        raise FactorError("query contains duplicate variable names")
    unknown = [v for v in names if v not in domains]
    if unknown:
        raise FactorError(f"query uses unknown variables {unknown!r}")
    return _canonical_scope(names, domains)


def _join_two(
    left: Factor, right: Factor, domains: Mapping[str, tuple[object, ...]]
) -> Factor:
    scope = _canonical_scope(set(left.scope) | set(right.scope), domains)
    common = tuple(v for v in left.scope if v in right.scope)
    left_pos = {v: i for i, v in enumerate(left.scope)}
    right_pos = {v: i for i, v in enumerate(right.scope)}
    index: dict[Key, list[tuple[Key, Number]]] = {}
    for key, value in right.entries.items():
        ck = tuple(key[right_pos[v]] for v in common)
        index.setdefault(ck, []).append((key, value))
    entries: dict[Key, Number] = {}
    for key, value in left.entries.items():
        ck = tuple(key[left_pos[v]] for v in common)
        for rkey, rvalue in index.get(ck, ()):
            product = value * rvalue
            if product == 0:
                continue
            outkey = tuple(
                key[left_pos[v]] if v in left_pos else rkey[right_pos[v]]
                for v in scope
            )
            if outkey in entries:
                # Reachable only through scalars, which join to a single row.
                total = entries[outkey] + product
                if total == 0:
                    del entries[outkey]
                else:
                    entries[outkey] = total
            else:
                entries[outkey] = product
    return Factor(scope, entries)


def _join_all(
    factors: Sequence[Factor], domains: Mapping[str, tuple[object, ...]]
) -> Factor:
    if not factors:
        raise FactorError("cannot join an empty list of factors")
    result = factors[0]
    for factor in factors[1:]:
        result = _join_two(result, factor, domains)
    return result


def _sum_out(
    factor: Factor, variable: str, domains: Mapping[str, tuple[object, ...]]
) -> Factor:
    if variable not in factor.scope:
        raise FactorError(f"factor does not contain variable {variable!r}")
    pos = factor.scope.index(variable)
    result_scope = tuple(v for v in factor.scope if v != variable)
    totals: dict[Key, Number] = {}
    for key, value in factor.entries.items():
        nk = key[:pos] + key[pos + 1 :]
        total = totals.get(nk, 0) + value
        if total == 0:
            totals.pop(nk, None)  # cancel immediately; never keep a zero row
        else:
            totals[nk] = total
    return Factor(result_scope, totals)


# ---------------------------------------------------------------------------
# Cluster state: each cluster is (original factor labels, marginal factor).
# ---------------------------------------------------------------------------


def _sort_state(state: Iterable[Cluster]) -> tuple[Cluster, ...]:
    return tuple(sorted(state, key=lambda cluster: tuple(sorted(cluster[0]))))


def _initial_state(factors: Mapping[str, Factor]) -> tuple[Cluster, ...]:
    return _sort_state(
        (frozenset({label}), factor) for label, factor in factors.items()
    )


def _step_from(
    state: Sequence[Cluster],
    variable: str,
    domains: Mapping[str, tuple[object, ...]],
) -> tuple[int, int, Factor, frozenset[str]]:
    """Join the clusters containing ``variable`` and sum the variable out.

    Returns ``(joined_rows, peak_rows, result_factor, merged_labels)``.
    ``joined_rows`` counts the non-zero combinations of the product stream.
    """

    parts = [cluster for cluster in state if variable in cluster[1].scope]
    if not parts:
        raise FactorError(
            f"eliminable variable {variable!r} is not present in any factor"
        )
    merged_labels = frozenset().union(*(cluster[0] for cluster in parts))
    ordered = sorted(parts, key=lambda cluster: tuple(sorted(cluster[0])))
    joined = _join_all([cluster[1] for cluster in ordered], domains)
    result = _sum_out(joined, variable, domains)
    joined_rows = joined.rows()
    peak_rows = sum(cluster[1].rows() for cluster in parts) + result.rows() + 1
    return joined_rows, peak_rows, result, merged_labels


def _advance(
    state: Sequence[Cluster],
    variable: str,
    domains: Mapping[str, tuple[object, ...]],
) -> tuple[tuple[Cluster, ...], int, int, Factor, frozenset[str]]:
    joined_rows, peak_rows, result, merged_labels = _step_from(
        state, variable, domains
    )
    remaining = [cluster for cluster in state if not (cluster[0] & merged_labels)]
    new_state = _sort_state(remaining + [(merged_labels, result)])
    return new_state, joined_rows, peak_rows, result, merged_labels


def _eliminable_variables(
    query: tuple[str, ...],
    factors: Mapping[str, Factor],
    domains: Mapping[str, tuple[object, ...]],
) -> tuple[str, ...]:
    used = {v for factor in factors.values() for v in factor.scope}
    return _canonical_scope(used - set(query), domains)


def _check_order(
    order: Iterable[str],
    eliminable: tuple[str, ...],
    domains: Mapping[str, tuple[object, ...]],
) -> tuple[str, ...]:
    if isinstance(order, (str, bytes)):
        raise FactorError("order must be a sequence of variable names")
    try:
        names = list(order)
    except TypeError as exc:
        raise FactorError("order must be a sequence of variable names") from exc
    if not all(isinstance(v, str) and v for v in names):
        raise FactorError("order variable names must be non-empty strings")
    if len(set(names)) != len(names):
        raise FactorError("order contains duplicate variable names")
    unknown = [v for v in names if v not in domains]
    if unknown:
        raise FactorError(f"order uses unknown variables {unknown!r}")
    expected = set(eliminable)
    given = set(names)
    if given != expected:
        missing = [v for v in eliminable if v not in given]
        extra = [v for v in names if v not in expected]
        raise FactorError(
            "order must eliminate exactly the non-query variables that occur "
            f"in factors; missing {missing!r}, not eliminable {extra!r}"
        )
    return tuple(names)


def _expand_to_query(
    product: Factor,
    query: tuple[str, ...],
    domains: Mapping[str, tuple[object, ...]],
) -> tuple[dict[Key, Number], int]:
    """Replicate rows over query variables absent from the product (factor 1)."""

    entries = dict(product.entries)
    scope = product.scope
    if not entries:
        return {}, 0
    for var in query:
        if var in scope:
            continue
        new_scope = _canonical_scope(set(scope) | {var}, domains)
        positions = {v: i for i, v in enumerate(scope)}
        new_entries: dict[Key, Number] = {}
        for key, value in entries.items():
            for var_value in domains[var]:
                nk = tuple(
                    var_value if v == var else key[positions[v]] for v in new_scope
                )
                new_entries[nk] = value
        entries = new_entries
        scope = new_scope
    return entries, len(entries)


@dataclass(frozen=True)
class StepTrace:
    """One elimination step.

    ``input_labels`` names the clusters merged by this step (each label set may
    cover several original factors); ``input_scopes`` and ``input_rows`` are the
    scopes and support sizes of the corresponding current tables.
    ``joined_rows`` is the number of non-zero product-stream combinations,
    ``result_rows`` the support size of the new table, and ``peak_rows`` the
    step's memory: ``sum(input_rows) + result_rows + 1`` (the extra row is the
    product-stream staging row).
    """

    variable: str
    input_labels: tuple[str, ...]
    input_scopes: tuple[tuple[str, ...], ...]
    input_rows: tuple[int, ...]
    joined_rows: int
    result_scope: tuple[str, ...]
    result_rows: int
    peak_rows: int
    result_entries: Mapping[Key, Number]


@dataclass(frozen=True)
class Plan:
    order: tuple[str, ...]
    steps: tuple[StepTrace, ...]
    total_cost: int
    peak_rows: int
    final_scope: tuple[str, ...]
    final_rows: int
    final_entries: Mapping[Key, Number]
    budget: int | None


def _run(
    domains: Mapping[str, tuple[object, ...]],
    factors: Mapping[str, Factor],
    query: tuple[str, ...],
    order: tuple[str, ...],
    budget: int | None,
) -> Plan:
    state = _initial_state(factors)
    steps: list[StepTrace] = []
    total_cost = 0
    peak_rows = 0
    for variable in order:
        parts = [cluster for cluster in state if variable in cluster[1].scope]
        ordered = sorted(parts, key=lambda cluster: tuple(sorted(cluster[0])))
        input_labels = tuple(sorted(label for cluster in parts for label in cluster[0]))
        input_scopes = tuple(cluster[1].scope for cluster in ordered)
        input_rows = tuple(cluster[1].rows() for cluster in ordered)
        state, joined_rows, step_peak, result, _ = _advance(state, variable, domains)
        total_cost += joined_rows
        peak_rows = max(peak_rows, step_peak)
        steps.append(
            StepTrace(
                variable=variable,
                input_labels=input_labels,
                input_scopes=input_scopes,
                input_rows=input_rows,
                joined_rows=joined_rows,
                result_scope=result.scope,
                result_rows=result.rows(),
                peak_rows=step_peak,
                result_entries=dict(result.entries),
            )
        )

    product = _join_all([cluster[1] for cluster in state], domains)
    unexpected = [v for v in product.scope if v not in query]
    if unexpected:  # pragma: no cover - guarded by _check_order
        raise FactorError(
            f"internal error: non-query variables remain after planning: {unexpected!r}"
        )
    final_entries, final_rows = _expand_to_query(product, query, domains)
    return Plan(
        order=order,
        steps=tuple(steps),
        total_cost=total_cost,
        peak_rows=peak_rows,
        final_scope=query,
        final_rows=final_rows,
        final_entries=final_entries,
        budget=budget,
    )


def _check_budget(budget: object) -> int | None:
    if budget is None:
        return None
    if isinstance(budget, bool) or not isinstance(budget, int):
        raise FactorError("peak_budget must be None or a non-negative integer")
    if budget < 0:
        raise FactorError("peak_budget must be non-negative")
    return budget


def execute(
    domains: Mapping[str, Iterable[object]],
    factors: FactorInput,
    query: Iterable[str],
    order: Iterable[str],
) -> Plan:
    """Execute a given elimination order and report tables and values.

    ``order`` must be a permutation of exactly the non-query variables that
    occur in the factors.  Budget is not enforced here.
    """

    dom = _validate_domains(domains)
    prepared = _prepare_factors(factors, dom)
    q = _normalise_query(query, dom)
    elim = _eliminable_variables(q, prepared, dom)
    checked = _check_order(order, elim, dom)
    return _run(dom, prepared, q, checked, None)


def _step_metrics(
    state: Sequence[Cluster], variable: str, domains
) -> tuple[int, int]:
    joined_rows, peak_rows, _, _ = _step_from(state, variable, domains)
    return joined_rows, peak_rows


def plan(
    domains: Mapping[str, Iterable[object]],
    factors: FactorInput,
    query: Iterable[str],
    peak_budget: int | None = None,
) -> Plan:
    """Find an elimination order with minimum total multiplication cost.

    Among all orders whose peak memory fits ``peak_budget`` (unconstrained when
    ``None``), the planner minimises the cumulative number of non-zero
    product-stream combinations.  Ties are broken by lower peak memory and then
    by the lexicographically smallest order in canonical variable order.
    """

    dom = _validate_domains(domains)
    prepared = _prepare_factors(factors, dom)
    q = _normalise_query(query, dom)
    elim = _eliminable_variables(q, prepared, dom)
    if len(elim) > MAX_ELIMINABLE:
        raise FactorError(
            f"{len(elim)} eliminable variables exceed the supported maximum "
            f"of {MAX_ELIMINABLE}"
        )
    budget = _check_budget(peak_budget)

    initial_state = _initial_state(prepared)
    state_cache: dict[frozenset[str], tuple[Cluster, ...]] = {frozenset(): initial_state}
    metrics_cache: dict[tuple[frozenset[str], str], tuple[int, int]] = {}
    order_index = {v: i for i, v in enumerate(dom)}

    def state_for(eliminated: frozenset[str]) -> tuple[Cluster, ...]:
        cached = state_cache.get(eliminated)
        if cached is not None:
            return cached
        last = max(eliminated, key=lambda v: order_index[v])
        previous = state_for(eliminated - {last})
        _, _, result, merged = _step_from(previous, last, dom)
        remaining = [cluster for cluster in previous if not (cluster[0] & merged)]
        built = _sort_state(remaining + [(merged, result)])
        state_cache[eliminated] = built
        return built

    def metrics(eliminated: frozenset[str], variable: str) -> tuple[int, int]:
        key = (eliminated, variable)
        cached = metrics_cache.get(key)
        if cached is None:
            cached = _step_metrics(state_for(eliminated), variable, dom)
            metrics_cache[key] = cached
        return cached

    best_order: tuple[str, ...] | None = None
    best_key: tuple[int, int] | None = None
    smallest_peak: int | None = None
    for candidate in itertools.permutations(elim):
        total = 0
        peak = 0
        eliminated: frozenset[str] = frozenset()
        for variable in candidate:
            step_cost, step_peak = metrics(eliminated, variable)
            total += step_cost
            peak = max(peak, step_peak)
            eliminated |= {variable}
        if smallest_peak is None or peak < smallest_peak:
            smallest_peak = peak
        if budget is not None and peak > budget:
            continue
        key = (total, peak)
        if best_key is None or key < best_key:
            best_key = key
            best_order = candidate

    if best_order is None:
        raise InfeasibleBudget(
            f"no elimination order fits peak budget {budget}; "
            f"smallest achievable peak is {smallest_peak}"
        )
    return _run(dom, prepared, q, best_order, budget)


def _validate_planning_inputs(
    domains: Mapping[str, Iterable[object]],
    factors: FactorInput,
    query: Iterable[str],
) -> tuple[dict[str, tuple[object, ...]], dict[str, Factor], tuple[str, ...], tuple[str, ...]]:
    dom = _validate_domains(domains)
    prepared = _prepare_factors(factors, dom)
    q = _normalise_query(query, dom)
    elim = _eliminable_variables(q, prepared, dom)
    if len(elim) > MAX_ELIMINABLE:
        raise FactorError(
            f"{len(elim)} eliminable variables exceed the supported maximum "
            f"of {MAX_ELIMINABLE}"
        )
    return dom, prepared, q, elim


def _greedy_order(
    dom: Mapping[str, tuple[object, ...]],
    prepared: Mapping[str, Factor],
    elim: tuple[str, ...],
    primary_scope: bool,
) -> tuple[str, ...]:
    """Greedy order that only looks at variable counts, never at row supports.

    ``primary_scope`` selects between minimum-fill (smallest result scope
    first, then fewest merged tables) and minimum-degree (fewest merged tables
    first, then smallest result scope).
    """

    scopes: dict[frozenset[str], tuple[str, ...]] = {
        labels: factor.scope for labels, factor in _initial_state(prepared)
    }
    remaining = list(elim)
    order: list[str] = []
    index = {v: i for i, v in enumerate(dom)}
    while remaining:
        best_var = None
        best_key = None
        for var in remaining:
            parts = [labels for labels, scope in scopes.items() if var in scope]
            merged_scope = set().union(*(scopes[labels] for labels in parts))
            result_scope = merged_scope - {var}
            count_key = (len(result_scope), len(parts), index[var])
            key = count_key if primary_scope else (count_key[1], count_key[0], index[var])
            if best_key is None or key < best_key:
                best_key = key
                best_var = var
        assert best_var is not None
        parts = [labels for labels, scope in scopes.items() if best_var in scope]
        merged_labels = frozenset().union(*parts)
        merged_scope = set().union(*(scopes[labels] for labels in parts))
        for labels in parts:
            scopes.pop(labels)
        scopes[merged_labels] = tuple(v for v in merged_scope if v != best_var)
        remaining.remove(best_var)
        order.append(best_var)
    return tuple(order)


def min_fill_order(
    domains: Mapping[str, Iterable[object]],
    factors: FactorInput,
    query: Iterable[str],
) -> tuple[str, ...]:
    """Greedy minimum-fill order: compares result-scope sizes and table counts.

    This heuristic ignores every row support and coefficient value; the
    planner's ``plan`` does not.  See README for a counterexample induced by
    negative-coefficient cancellation.
    """

    dom, prepared, _, elim = _validate_planning_inputs(domains, factors, query)
    return _greedy_order(dom, prepared, elim, primary_scope=True)


def min_degree_order(
    domains: Mapping[str, Iterable[object]],
    factors: FactorInput,
    query: Iterable[str],
) -> tuple[str, ...]:
    """Greedy minimum-degree order: compares table counts and result-scope sizes."""

    dom, prepared, _, elim = _validate_planning_inputs(domains, factors, query)
    return _greedy_order(dom, prepared, elim, primary_scope=False)


def describe(report: Plan) -> str:
    """Render a readable summary of the steps and the final table."""

    lines = ["order: " + (", ".join(report.order) if report.order else "(none)")]
    for step in report.steps:
        scopes = ", ".join("(" + ",".join(s) + ")" for s in step.input_scopes)
        lines.append(
            f"  eliminate {step.variable}: inputs {scopes} rows {step.input_rows} "
            f"-> joined {step.joined_rows} -> result rows {step.result_rows} "
            f"(scope ({','.join(step.result_scope)})) peak {step.peak_rows}"
        )
    lines.append(f"total product-stream combinations: {report.total_cost}")
    lines.append(f"peak memory rows: {report.peak_rows}")
    lines.append(
        f"final scope ({','.join(report.final_scope)}) rows {report.final_rows}"
    )
    for key, value in report.final_entries.items():
        lines.append(f"  {key!r} -> {value}")
    return "\n".join(lines)
