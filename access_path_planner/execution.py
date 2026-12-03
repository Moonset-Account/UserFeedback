"""Concrete table execution and row-by-row verification.

The planner reasons over declared domains; this module makes the chosen plan
actually runnable on a local synthetic table:

* a partial index scan returns the primary keys of rows whose index
  predicate is exactly ``TRUE``;
* a merge unions those key sets and deduplicates by primary key;
* the table is then revisited (``回表``) and the query predicate is
  re-evaluated under the concrete binding;
* the resulting key list is compared, binding by binding, with a naive
  full-table query.

Everything is in-process and deterministic; no database or network is used.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from .evaluator import eval3
from .expressions import render
from .model import Column, PlannerConfig, Plan
from .trivalue import Tri


class IllegalRowError(ValueError):
    """A supplied row violates a table CHECK constraint (FALSE result)."""


# ---------------------------------------------------------------------------
# Parameter bindings
# ---------------------------------------------------------------------------


def iter_bindings(config: PlannerConfig) -> Iterable[dict[str, int]]:
    """All Cartesian-product bindings of the declared parameter ranges."""
    names = [parameter.name for parameter in config.parameters]
    ranges = [
        range(parameter.lo, parameter.hi + 1) for parameter in config.parameters
    ]
    for combo in itertools.product(*ranges):
        yield dict(zip(names, combo))


def all_bindings(config: PlannerConfig, limit: int = 5000) -> list[dict[str, int]]:
    bindings = list(iter_bindings(config))
    if len(bindings) > limit:
        raise ValueError(
            f"{len(bindings)} bindings exceed the explicit limit {limit}; "
            "use critical_bindings() or pass a larger limit"
        )
    return bindings


def critical_values(column: Column) -> list[Optional[int]]:
    """Small boundary-focused value set for a column (NULL + endpoints + 0)."""
    values: list[Optional[int]] = []
    if column.nullable:
        values.append(None)
    candidates = {column.lo, column.hi}
    if column.lo <= 0 <= column.hi:
        candidates.add(0)
    for value in sorted(candidates):
        values.append(value)
    return values


def critical_bindings(
    config: PlannerConfig, extra: Sequence[dict[str, int]] = ()
) -> list[dict[str, int]]:
    """Boundary-focused binding suite plus caller-supplied extra bindings."""
    per_parameter: list[list[int]] = []
    for parameter in config.parameters:
        values = {parameter.lo, parameter.hi}
        if parameter.lo <= 0 <= parameter.hi:
            values.add(0)
        per_parameter.append(sorted(values))
    names = [parameter.name for parameter in config.parameters]
    result: list[dict[str, int]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(binding: dict[str, int]) -> None:
        key = tuple(binding.get(name) for name in names)
        if key not in seen:
            seen.add(key)
            result.append(dict(binding))

    for combo in itertools.product(*per_parameter):
        add(dict(zip(names, combo)))
    for binding in extra:
        add(binding)
    return result


def verification_bindings(
    config: PlannerConfig, extra: Sequence[dict[str, int]] = (), limit: int = 5000
) -> list[dict[str, int]]:
    """Use every binding when the product is small, otherwise boundary suite."""
    total = 1
    for parameter in config.parameters:
        total *= parameter.cardinality
    if total <= limit:
        bindings = all_bindings(config, limit=limit)
        existing = {tuple(b[n] for n in (p.name for p in config.parameters))
                    for b in bindings}
        for binding in extra:
            key = tuple(binding.get(p.name) for p in config.parameters)
            if key not in existing:
                bindings.append(dict(binding))
                existing.add(key)
        return bindings
    return critical_bindings(config, extra=extra)


# ---------------------------------------------------------------------------
# Execution records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BindingCheck:
    binding: dict[str, int]
    expected_pks: list[Any]
    actual_pks: list[Any]

    @property
    def ok(self) -> bool:
        return self.expected_pks == self.actual_pks

    @property
    def missing_pks(self) -> list[Any]:
        return [pk for pk in self.expected_pks if pk not in set(self.actual_pks)]

    @property
    def extra_pks(self) -> list[Any]:
        return [pk for pk in self.actual_pks if pk not in set(self.expected_pks)]


@dataclass
class PlanExecution:
    plan: Plan
    binding: dict[str, int]
    matched_pks: list[Any]
    index_pk_sets: dict[str, set[Any]] = field(default_factory=dict)
    union_pks: list[Any] = field(default_factory=list)
    recheck_dropped_pks: list[Any] = field(default_factory=list)


@dataclass
class VerificationReport:
    ok: bool
    checks: list[BindingCheck]
    executions: list[PlanExecution]

    def failures(self) -> list[BindingCheck]:
        return [check for check in self.checks if not check.ok]

    def summary(self) -> str:
        total = len(self.checks)
        passed = total - len(self.failures())
        lines = [f"verified {passed}/{total} bindings"]
        for check in self.failures():
            lines.append(
                f"  FAIL binding {check.binding}: missing={check.missing_pks} "
                f"extra={check.extra_pks} expected={check.expected_pks} "
                f"actual={check.actual_pks}"
            )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Concrete table
# ---------------------------------------------------------------------------


class ConcreteTable:
    """An in-memory table whose rows are mappings column name -> value."""

    def __init__(
        self,
        config: PlannerConfig,
        rows: Sequence[dict[str, Optional[int]]],
        *,
        validate_checks: bool = True,
    ):
        self.config = config
        self.pk_name = config.primary_key
        self.rows: list[dict[str, Optional[int]]] = [dict(row) for row in rows]
        self._by_pk: dict[Any, dict[str, Optional[int]]] = {}

        column_names = {column.name for column in config.columns}
        pk_column = config.column(self.pk_name)

        for position, row in enumerate(self.rows):
            missing = column_names - set(row)
            if missing:
                raise ValueError(f"row #{position} is missing columns {sorted(missing)}")

            pk = row[self.pk_name]
            if pk is None:
                raise ValueError(f"row #{position}: primary key {self.pk_name!r} is NULL")
            if pk in self._by_pk:
                raise ValueError(f"duplicate primary key {pk!r}")
            self._by_pk[pk] = row

            for column in config.columns:
                value = row[column.name]
                if value is None:
                    if not column.nullable:
                        raise ValueError(
                            f"row #{position}: NOT NULL column {column.name!r} is NULL"
                        )
                    continue
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TypeError(
                        f"row #{position}: column {column.name!r} expects int or NULL, "
                        f"got {type(value).__name__}"
                    )
                if not (column.lo <= value <= column.hi):
                    raise ValueError(
                        f"row #{position}: column {column.name!r}={value} outside "
                        f"domain [{column.lo}, {column.hi}]"
                    )

            if validate_checks:
                self._assert_legal(row, position)

    def __len__(self) -> int:
        return len(self.rows)

    def _assert_legal(self, row: dict[str, Optional[int]], position: int) -> None:
        for check in self.config.checks:
            truth = eval3(check, row, {})
            if truth is Tri.FALSE:
                raise IllegalRowError(
                    f"row #{position} (pk={row.get(self.pk_name)!r}) violates CHECK "
                    f"{render(check)!r}: evaluated FALSE"
                )

    def is_legal_row(self, row: dict[str, Optional[int]]) -> bool:
        return all(eval3(check, row, {}) is not Tri.FALSE
                   for check in self.config.checks)

    def row_by_pk(self, pk: Any) -> dict[str, Optional[int]]:
        return self._by_pk[pk]

    # -- naive full table query ----------------------------------------
    def full_scan_pks(self, binding: Mapping[str, int]) -> list[Any]:
        """Rows satisfying the query under ``binding`` (TRUE only), PK sorted."""
        matched = []
        for row in self.rows:
            if eval3(self.config.query, row, binding) is Tri.TRUE:
                matched.append(row[self.pk_name])
        return sorted(matched)

    # -- simulated partial indexes --------------------------------------
    def index_pks(self, index_name: str) -> set[Any]:
        """Primary keys stored in the partial index (predicate exactly TRUE)."""
        index = self.config.index(index_name)
        members: set[Any] = set()
        for row in self.rows:
            if eval3(index.predicate, row, {}) is Tri.TRUE:
                members.add(row[self.pk_name])
        return members

    # -- plan execution -------------------------------------------------
    def execute(self, plan: Plan, binding: Mapping[str, int]) -> PlanExecution:
        if plan.kind == "full_scan":
            matched = self.full_scan_pks(binding)
            return PlanExecution(
                plan=plan,
                binding=dict(binding),
                matched_pks=matched,
                union_pks=list(matched),
            )

        index_sets = {name: self.index_pks(name) for name in plan.index_names}
        union: set[Any] = set()
        for members in index_sets.values():
            union |= members

        # Dedup by primary key is implicit in the key sets; revisit the table
        # and re-check the parameterised query on every merged row.
        matched: list[Any] = []
        dropped: list[Any] = []
        for pk in sorted(union):
            row = self._by_pk[pk]
            if eval3(self.config.query, row, binding) is Tri.TRUE:
                matched.append(pk)
            else:
                dropped.append(pk)

        return PlanExecution(
            plan=plan,
            binding=dict(binding),
            matched_pks=matched,
            index_pk_sets=index_sets,
            union_pks=sorted(union),
            recheck_dropped_pks=dropped,
        )

    def verify(
        self,
        plan: Plan,
        bindings: Optional[Sequence[dict[str, int]]] = None,
        *,
        extra_bindings: Sequence[dict[str, int]] = (),
    ) -> VerificationReport:
        """Run ``plan`` and the full-table query on every supplied binding."""
        if bindings is None:
            bindings = verification_bindings(self.config, extra=extra_bindings)
        checks: list[BindingCheck] = []
        executions: list[PlanExecution] = []
        for binding in bindings:
            execution = self.execute(plan, binding)
            expected = self.full_scan_pks(binding)
            checks.append(
                BindingCheck(
                    binding=dict(binding),
                    expected_pks=expected,
                    actual_pks=execution.matched_pks,
                )
            )
            executions.append(execution)
        return VerificationReport(
            ok=all(check.ok for check in checks),
            checks=checks,
            executions=executions,
        )


# ---------------------------------------------------------------------------
# Synthetic data builders
# ---------------------------------------------------------------------------


def make_table(
    config: PlannerConfig,
    rows: Sequence[dict[str, Optional[int]]],
    *,
    validate_checks: bool = True,
) -> ConcreteTable:
    return ConcreteTable(config, rows, validate_checks=validate_checks)


def boundary_table(config: PlannerConfig) -> ConcreteTable:
    """Build a legal table from boundary value combinations.

    Every non-primary-key column takes values from its boundary-focused set
    (NULL / domain endpoints / zero when in range); only rows satisfying all
    CHECKs are kept, and primary keys are assigned sequentially from the
    PK column's lower bound.
    """
    pk_name = config.primary_key
    pk_column = config.column(pk_name)
    other_columns = [c for c in config.columns if c.name != pk_name]
    value_sets = [critical_values(column) for column in other_columns]

    rows: list[dict[str, Optional[int]]] = []
    pk = pk_column.lo
    for combo in itertools.product(*value_sets):
        row: dict[str, Optional[int]] = {pk_name: pk}
        for column, value in zip(other_columns, combo):
            row[column.name] = value
        if all(eval3(check, row, {}) is not Tri.FALSE for check in config.checks):
            if pk > pk_column.hi:
                raise RuntimeError("PK domain too small for boundary combinations")
            rows.append(row)
            pk += 1
    return ConcreteTable(config, rows, validate_checks=True)


def random_legal_table(
    config: PlannerConfig,
    n_rows: int = 40,
    seed: int = 20261204,
    *,
    null_probability: float = 0.25,
) -> ConcreteTable:
    """Deterministic seeded random legal table with unique primary keys."""
    rng = random.Random(seed)
    pk_column = config.column(config.primary_key)
    other_columns = [c for c in config.columns if c.name != config.primary_key]

    if n_rows > pk_column.hi - pk_column.lo + 1:
        raise ValueError("n_rows exceeds primary key domain cardinality")

    pk_values = rng.sample(
        range(pk_column.lo, pk_column.hi + 1), n_rows
    )
    rows: list[dict[str, Optional[int]]] = []
    attempts = 0
    while len(rows) < n_rows and attempts < n_rows * 200:
        attempts += 1
        row: dict[str, Optional[int]] = {
            config.primary_key: pk_values[len(rows)]
        }
        for column in other_columns:
            if column.nullable and rng.random() < null_probability:
                row[column.name] = None
            else:
                row[column.name] = rng.randint(column.lo, column.hi)
        if all(eval3(check, row, {}) is not Tri.FALSE for check in config.checks):
            rows.append(row)
    if len(rows) < n_rows:
        raise RuntimeError(
            f"could only generate {len(rows)}/{n_rows} legal rows; "
            "widen domains or relax CHECKs"
        )
    return ConcreteTable(config, rows, validate_checks=True)
