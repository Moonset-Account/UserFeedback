"""Immutable value objects for the statement auditing executor.

The public vocabulary is:

* :class:`Table` / :class:`ForeignKey` - schema description.
* :class:`Update` / :class:`Delete` - the only operations a statement may carry.
* :class:`RowImage`, :class:`RowChange`, :class:`TableTransition` - the
  per-table before/after row images produced by one statement.
* :class:`ConstraintViolation`, :class:`StatementResult` - outcome of a
  statement.
* :class:`StateSnapshot` - a read-only view of the database between statements.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

__all__ = [
    "TableConfigError",
    "ForeignKey",
    "Table",
    "RowImage",
    "RowChange",
    "TableTransition",
    "ConstraintViolation",
    "StatementResult",
    "StateSnapshot",
    "Update",
    "Delete",
]


class TableConfigError(ValueError):
    """Raised for an invalid schema or an unusable initial row set."""


def _column_tuple(field_name: str, value: Any) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Iterable):
        raise TableConfigError(
            f"{field_name} must be a sequence of column names, not a single string"
        )
    columns = tuple(value)
    if not columns:
        raise TableConfigError(f"{field_name} must not be empty")
    for column in columns:
        if not isinstance(column, str) or not column:
            raise TableConfigError(f"{field_name} must contain non-empty strings")
    if len(set(columns)) != len(columns):
        raise TableConfigError(f"{field_name} must not contain duplicate columns")
    return columns


@dataclass(frozen=True)
class ForeignKey:
    """Child columns -> parent key columns, aligned position by position."""

    child_columns: tuple[str, ...]
    parent_columns: tuple[str, ...]

    def __post_init__(self) -> None:
        child = _column_tuple("ForeignKey.child_columns", self.child_columns)
        parent = _column_tuple("ForeignKey.parent_columns", self.parent_columns)
        if len(child) != len(parent):
            raise TableConfigError(
                "ForeignKey child_columns and parent_columns must have equal length"
            )
        object.__setattr__(self, "child_columns", child)
        object.__setattr__(self, "parent_columns", parent)


@dataclass(frozen=True, eq=False)
class Table:
    """Schema of one table.

    ``row_id_column`` is an internal, immutable row number: it is not a
    business column and never changes, not even when ``key_columns`` (the
    mutable business primary key) is renamed.  Row data is supplied to the
    executor as ``{row_id: {column: value}}`` so stable row numbers are part
    of the input.
    """

    name: str
    columns: tuple[str, ...]
    key_columns: tuple[str, ...]
    row_id_column: str = "__row_id"
    unique_columns: tuple[tuple[str, ...], ...] = ()
    foreign_key: ForeignKey | None = None
    parent: Table | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise TableConfigError("Table.name must be a non-empty string")
        columns = _column_tuple("columns", self.columns)
        key_columns = _column_tuple("key_columns", self.key_columns)
        if not isinstance(self.row_id_column, str) or not self.row_id_column:
            raise TableConfigError("row_id_column must be a non-empty string")
        if self.row_id_column in columns:
            raise TableConfigError("row_id_column must not be a business column")
        missing = [column for column in key_columns if column not in columns]
        if missing:
            raise TableConfigError(
                f"key_columns {missing!r} are not present in columns"
            )
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "key_columns", key_columns)

        unique_sets: list[tuple[str, ...]] = []
        for columns_spec in self.unique_columns:
            columns_tuple = _column_tuple("unique_columns", columns_spec)
            missing = [column for column in columns_tuple if column not in columns]
            if missing:
                raise TableConfigError(
                    f"unique_columns {missing!r} are not present in columns"
                )
            if columns_tuple in unique_sets or columns_tuple == key_columns:
                raise TableConfigError(
                    f"unique_columns {columns_tuple!r} duplicates another unique key"
                )
            unique_sets.append(columns_tuple)
        object.__setattr__(self, "unique_columns", tuple(unique_sets))

        if self.foreign_key is None:
            if self.parent is not None:
                raise TableConfigError("parent is only meaningful together with foreign_key")
            return

        if not isinstance(self.foreign_key, ForeignKey):
            raise TableConfigError("foreign_key must be a ForeignKey instance")
        if not isinstance(self.parent, Table):
            raise TableConfigError("a table with foreign_key must reference its parent table")
        if self.parent.foreign_key is not None:
            raise TableConfigError("only a two-level parent/child schema is supported")
        if self.parent.name == self.name:
            raise TableConfigError("parent and child tables must have different names")
        foreign_key = self.foreign_key
        if foreign_key.parent_columns != self.parent.key_columns:
            raise TableConfigError(
                "foreign_key.parent_columns must be exactly the parent key columns"
            )
        missing = [
            column for column in foreign_key.child_columns if column not in columns
        ]
        if missing:
            raise TableConfigError(
                f"foreign_key child columns {missing!r} are not present in columns"
            )
        object.__setattr__(self, "foreign_key", foreign_key)

    @classmethod
    def child_of(
        cls,
        parent: Table,
        *,
        name: str,
        columns: Iterable[str],
        key_columns: Iterable[str],
        fk_columns: Iterable[str],
        row_id_column: str = "__row_id",
        unique_columns: Iterable[Iterable[str]] = (),
    ) -> "Table":
        """Create a child table whose FK references ``parent.key_columns``."""

        child_columns = _column_tuple("fk_columns", fk_columns)
        return cls(
            name=name,
            columns=tuple(columns),
            key_columns=tuple(key_columns),
            row_id_column=row_id_column,
            unique_columns=tuple(tuple(spec) for spec in unique_columns),
            foreign_key=ForeignKey(child_columns, tuple(parent.key_columns)),
            parent=parent,
        )

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return f"Table(name={self.name!r}, key_columns={self.key_columns!r})"


@dataclass(frozen=True)
class RowImage:
    """A business-column image of one row, aligned by stable ``row_id``."""

    table: str
    row_id: Hashable
    values: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    def value(self, column: str) -> Any:
        return self.values[column]

    def to_dict(self) -> dict[str, Any]:
        return dict(self.values)


@dataclass(frozen=True)
class RowChange:
    """The complete change of one row inside one statement.

    ``before`` is the row image at statement start and ``after`` is the row
    image at statement end.  ``after is None`` means the row was deleted.
    ``causes`` contains ``"user"``, ``"cascade"`` or both; a row touched by a
    user operation and by a key-rename cascade still yields exactly one
    ``RowChange``.
    """

    row_id: Hashable
    before: RowImage | None
    after: RowImage | None
    causes: frozenset[str]

    @property
    def deleted(self) -> bool:
        return self.before is not None and self.after is None

    @property
    def caused_by_user(self) -> bool:
        return "user" in self.causes

    @property
    def caused_by_cascade(self) -> bool:
        return "cascade" in self.causes


@dataclass(frozen=True)
class TableTransition:
    """Transition table of one table for one statement.

    ``before`` holds the statement-start images and ``after`` the
    statement-end images, both keyed by the stable row id.  Only rows whose
    state actually differs between statement start and end are present; a
    statement that sets a column and later sets it back contributes no row.
    Deleted rows appear in ``before`` but not in ``after``.
    """

    table: str
    changes: tuple[RowChange, ...]
    before: Mapping[Hashable, RowImage]
    after: Mapping[Hashable, RowImage]
    row_ids: tuple[Hashable, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "changes", tuple(self.changes))
        object.__setattr__(self, "before", MappingProxyType(dict(self.before)))
        object.__setattr__(self, "after", MappingProxyType(dict(self.after)))
        object.__setattr__(self, "row_ids", tuple(self.row_ids))

    def __len__(self) -> int:
        return len(self.changes)

    def __iter__(self):
        return iter(self.changes)

    def has_row(self, row_id: Hashable) -> bool:
        return row_id in self.before or row_id in self.after

    def is_deleted(self, row_id: Hashable) -> bool:
        return row_id in self.before and row_id not in self.after

    def change_for(self, row_id: Hashable) -> RowChange:
        for change in self.changes:
            if change.row_id == row_id:
                return change
        raise KeyError(f"row {row_id!r} is not part of the transition table")

    @property
    def changes_by_row_id(self) -> Mapping[Hashable, RowChange]:
        return MappingProxyType({change.row_id: change for change in self.changes})

    def to_dict(self) -> dict[str, Any]:
        """A plain-data rendering useful for reports and assertions."""
        return {
            "table": self.table,
            "rows": [
                {
                    "row_id": change.row_id,
                    "before": None if change.before is None else dict(change.before.values),
                    "after": None if change.after is None else dict(change.after.values),
                    "causes": sorted(change.causes),
                }
                for change in self.changes
            ],
        }


@dataclass(frozen=True)
class ConstraintViolation:
    """One failed post-statement constraint check.

    ``kind`` is ``"UNIQUE"``, ``"FOREIGN_KEY"`` or ``"INVALID_OPERATION"``.
    """

    kind: str
    table: str
    columns: tuple[str, ...]
    row_ids: tuple[Hashable, ...]
    key: tuple[Any, ...] | None
    detail: str

    def __str__(self) -> str:
        return f"{self.kind} on {self.table}({', '.join(self.columns)}): {self.detail}"


@dataclass(frozen=True)
class StatementResult:
    """Outcome of one statement.

    ``transitions`` is only populated when the statement committed.  On any
    failure it is empty: no transition-table notification is published and the
    database stays exactly as it was before the statement.
    """

    statement_id: str
    committed: bool
    before_version: int
    after_version: int
    transitions: Mapping[str, TableTransition]
    violations: tuple[ConstraintViolation, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "transitions", MappingProxyType(dict(self.transitions)))
        object.__setattr__(self, "violations", tuple(self.violations))

    @property
    def tables(self) -> tuple[str, ...]:
        return tuple(self.transitions)

    def transition(self, table: str | Table) -> TableTransition | None:
        name = table.name if isinstance(table, Table) else table
        return self.transitions.get(name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "committed": self.committed,
            "before_version": self.before_version,
            "after_version": self.after_version,
            "violations": [
                {
                    "kind": violation.kind,
                    "table": violation.table,
                    "columns": list(violation.columns),
                    "row_ids": list(violation.row_ids),
                    "key": None if violation.key is None else list(violation.key),
                    "detail": violation.detail,
                }
                for violation in self.violations
            ],
            "transitions": {
                name: transition.to_dict()
                for name, transition in self.transitions.items()
            },
        }


@dataclass(frozen=True)
class StateSnapshot:
    """Read-only view of the committed state between statements."""

    version: int
    tables: Mapping[str, Mapping[Hashable, RowImage]]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "tables",
            MappingProxyType(
                {name: MappingProxyType(dict(rows)) for name, rows in self.tables.items()}
            ),
        )

    def rows(self, table: str | Table) -> Mapping[Hashable, RowImage]:
        name = table.name if isinstance(table, Table) else table
        if name not in self.tables:
            raise KeyError(f"unknown table {name!r}")
        return self.tables[name]


@dataclass(frozen=True)
class Update:
    """Set one or more business columns of an existing row."""

    table: str | Table
    row_id: Hashable
    values: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.values, Mapping):
            raise TableConfigError("Update.values must be a mapping")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@dataclass(frozen=True)
class Delete:
    """Delete an existing row."""

    table: str | Table
    row_id: Hashable
