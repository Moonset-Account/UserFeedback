"""Input domain model and planner result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence, Union

from .expressions import Expr
from .parser import parse_predicate
from .trivalue import Tri


PredicateInput = Union[str, Expr]


@dataclass(frozen=True)
class Column:
    """A nullable integer table column with its inclusive value domain."""

    name: str
    lo: int
    hi: int
    nullable: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("column name must be a non-empty string")
        if not isinstance(self.lo, int) or isinstance(self.lo, bool):
            raise TypeError(f"column {self.name!r}: lo must be an int")
        if not isinstance(self.hi, int) or isinstance(self.hi, bool):
            raise TypeError(f"column {self.name!r}: hi must be an int")
        if self.lo > self.hi:
            raise ValueError(f"column {self.name!r}: lo ({self.lo}) > hi ({self.hi})")

    @property
    def cardinality(self) -> int:
        """Number of concrete values in the domain (NULL counts once)."""
        return self.hi - self.lo + 1 + (1 if self.nullable else 0)


@dataclass(frozen=True)
class Parameter:
    """A query parameter with its inclusive integer binding range."""

    name: str
    lo: int
    hi: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("parameter name must be a non-empty string")
        if self.lo > self.hi:
            raise ValueError(f"parameter {self.name!r}: lo ({self.lo}) > hi ({self.hi})")

    @property
    def cardinality(self) -> int:
        return self.hi - self.lo + 1


@dataclass(frozen=True)
class IndexSpec:
    """A partial index.

    The index contains exactly the rows for which ``predicate`` evaluates to
    ``TRUE`` (rows yielding ``FALSE`` or ``UNKNOWN`` are not indexed).
    ``scan_cost`` is the cost of scanning this index once.
    """

    name: str
    predicate: Expr
    scan_cost: float

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("index name must be a non-empty string")
        if not isinstance(self.scan_cost, (int, float)) or isinstance(
            self.scan_cost, bool
        ):
            raise TypeError(f"index {self.name!r}: scan_cost must be a number")
        if self.scan_cost < 0:
            raise ValueError(f"index {self.name!r}: scan_cost must be non-negative")
        predicate = self.predicate
        if isinstance(predicate, str):
            predicate = parse_predicate(predicate)
        if not isinstance(predicate, Expr):
            raise TypeError(f"index {self.name!r}: predicate must be a predicate expression")
        object.__setattr__(self, "predicate", predicate)
        object.__setattr__(self, "scan_cost", float(self.scan_cost))


@dataclass
class PlannerConfig:
    """Everything the planner needs to reason about one query."""

    columns: Sequence[Column]
    query: PredicateInput
    indexes: Sequence[IndexSpec] = field(default_factory=tuple)
    checks: Sequence[PredicateInput] = field(default_factory=tuple)
    parameters: Sequence[Parameter] = field(default_factory=tuple)
    primary_key: str = "id"
    table_scan_cost: float = 1.0

    def __post_init__(self) -> None:
        self.columns = tuple(self.columns)
        self.indexes = tuple(self.indexes)
        self.checks = tuple(self.checks)
        self.parameters = tuple(self.parameters)

        if not self.columns:
            raise ValueError("at least one column is required")
        names = [c.name for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate column names: {names}")
        if self.primary_key not in names:
            raise ValueError(
                f"primary_key {self.primary_key!r} is not among columns {names}"
            )
        pk_column = self.column(self.primary_key)
        if pk_column.nullable:
            raise ValueError(f"primary key column {self.primary_key!r} must be NOT NULL")

        pnames = [p.name for p in self.parameters]
        if len(set(pnames)) != len(pnames):
            raise ValueError(f"duplicate parameter names: {pnames}")

        if len(self.indexes) > 8:
            raise ValueError(f"at most 8 indexes are supported, got {len(self.indexes)}")
        inames = [i.name for i in self.indexes]
        if len(set(inames)) != len(inames):
            raise ValueError(f"duplicate index names: {inames}")
        if not isinstance(self.table_scan_cost, (int, float)) or self.table_scan_cost < 0:
            raise ValueError("table_scan_cost must be a non-negative number")
        self.table_scan_cost = float(self.table_scan_cost)

        if isinstance(self.query, str):
            self.query = parse_predicate(self.query)
        if not isinstance(self.query, Expr):
            raise TypeError("query must be a predicate string or AST expression")

        parsed_checks: list[Expr] = []
        for check in self.checks:
            parsed_check = parse_predicate(check) if isinstance(check, str) else check
            if not isinstance(parsed_check, Expr):
                raise TypeError("each CHECK must be a predicate expression")
            parsed_checks.append(parsed_check)
        self.checks = tuple(parsed_checks)

        # Reference validation.
        column_names = set(names)
        param_names = set(pnames)

        def validate_refs(expr: Expr, *, allow_params: bool, what: str) -> None:
            from .expressions import ColumnRef, ParamRef, iter_nodes

            for node in iter_nodes(expr):
                if isinstance(node, ColumnRef) and node.name not in column_names:
                    raise ValueError(
                        f"{what} references unknown column {node.name!r}; "
                        f"known columns: {sorted(column_names)}"
                    )
                if isinstance(node, ParamRef):
                    if not allow_params:
                        raise ValueError(
                            f"{what} must not reference query parameter :{node.name}"
                        )
                    if node.name not in param_names:
                        raise ValueError(
                            f"{what} references undeclared parameter :{node.name}; "
                            f"declared parameters: {sorted(param_names)}"
                        )

        validate_refs(self.query, allow_params=True, what="query")
        for check in self.checks:
            validate_refs(check, allow_params=False, what="CHECK constraint")
        for index in self.indexes:
            validate_refs(index.predicate, allow_params=False, what=f"index {index.name!r}")

    # -- lookups --------------------------------------------------------
    def column(self, name: str) -> Column:
        for column in self.columns:
            if column.name == name:
                return column
        raise KeyError(f"unknown column {name!r}")

    def parameter(self, name: str) -> Parameter:
        for parameter in self.parameters:
            if parameter.name == name:
                return parameter
        raise KeyError(f"unknown parameter {name!r}")

    def index(self, name: str) -> IndexSpec:
        for index in self.indexes:
            if index.name == name:
                return index
        raise KeyError(f"unknown index {name!r}")

    def canonical_index_names(self, names: Sequence[str]) -> tuple[str, ...]:
        """Return ``names`` ordered as they were declared in the config."""
        requested = tuple(names)
        unknown = [n for n in requested if not any(i.name == n for i in self.indexes)]
        if unknown:
            raise KeyError(f"unknown index name(s): {unknown}")
        order = {index.name: pos for pos, index in enumerate(self.indexes)}
        return tuple(sorted(requested, key=lambda n: order[n]))


@dataclass(frozen=True)
class Witness:
    """A concrete legal row + parameter binding proving a combo misses rows."""

    row: dict[str, Optional[int]]
    parameters: dict[str, int]
    query_truth: Tri
    check_truth: tuple[tuple[str, Tri], ...]
    index_truth: dict[str, Tri]

    def summary(self) -> str:
        row_text = ", ".join(f"{k}={v!r}" for k, v in self.row.items())
        param_text = ", ".join(f":{k}={v}" for k, v in self.parameters.items())
        index_text = ", ".join(f"{n}={t.name}" for n, t in self.index_truth.items())
        check_text = ", ".join(f"{label}={t.name}" for label, t in self.check_truth)
        return (
            f"legal row ({row_text}); parameters {{{param_text}}}; "
            f"query={self.query_truth.name}; CHECKs [{check_text}]; "
            f"index predicates [{index_text}]"
        )


@dataclass(frozen=True)
class CombinationReport:
    """Completeness and cost of one candidate access path."""

    kind: str  # "full_scan" | "index_merge"
    index_names: tuple[str, ...]
    cost: float
    complete: bool
    witness: Optional[Witness] = None

    @property
    def label(self) -> str:
        if self.kind == "full_scan":
            return "FULL TABLE SCAN"
        return "MERGE[" + ", ".join(self.index_names) + "]"


@dataclass(frozen=True)
class Plan:
    """The planner's chosen access path."""

    kind: str
    index_names: tuple[str, ...]
    cost: float

    @property
    def label(self) -> str:
        if self.kind == "full_scan":
            return "full table scan"
        return "merge indexes (" + ", ".join(self.index_names) + ")"


@dataclass
class PlanResult:
    """Outcome of :meth:`Planner.plan`."""

    config: PlannerConfig
    best: Plan
    full_scan: CombinationReport
    reports: list[CombinationReport]
    index_reports: dict[tuple[str, ...], CombinationReport]

    def report_for(self, names: Union[str, Sequence[str]]) -> CombinationReport:
        if isinstance(names, str):
            key = (names,)
        else:
            key = tuple(names)
        key = self.config.canonical_index_names(key)
        if key not in self.index_reports:
            raise KeyError(f"no report for index combination {key}")
        return self.index_reports[key]

    def witness_for(self, names: Union[str, Sequence[str]]) -> Optional[Witness]:
        """Return a counterexample witness for an incomplete combo, else ``None``."""
        return self.report_for(names).witness

    def complete_index_plans(self) -> list[CombinationReport]:
        return [report for report in self.reports
                if report.kind == "index_merge" and report.complete]

    def ranked(self) -> list[CombinationReport]:
        """All candidates sorted by the optimizer's selection key."""
        return sorted(
            [self.full_scan, *self.reports],
            key=lambda r: (
                r.cost,
                0 if r.kind == "index_merge" else 1,
                len(r.index_names),
                r.index_names,
            ),
        )
