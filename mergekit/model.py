"""Core data model for the constraint-aware three-way merge module.

Design invariants
-----------------
* Every row has a **stable row identifier** (the key of the nested table
  mapping, or ``_rid`` in record form).  It is the identity used by the
  three-way merge and is never stored as a mutable business column.
* The **business primary key** is an ordinary, mutable group of columns
  declared on :class:`TableSchema.business_key`.  Foreign keys reference
  those columns by name.
* A :class:`Schema` declares, per table: column nullability, composite
  unique keys (the business key is implicitly unique), and cross-table
  foreign keys addressed through business-key columns.

The module depends only on the Python standard library.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

#: Reserved key used when rows are supplied as flat records instead of the
#: native ``{table: {stable_rid: {column: value}}}`` mapping.
RID_KEY = "_rid"


class MergeKitError(Exception):
    """Base class for all errors raised by :mod:`mergekit`."""


class SchemaError(MergeKitError):
    """The declared schema is invalid (unknown columns/tables/keys)."""


class MergeInputError(MergeKitError):
    """Merge input data does not match the declared schema."""


@dataclass(frozen=True)
class ColumnSpec:
    """A single column declaration.

    ``nullable=False`` is the SQL ``NOT NULL`` declaration checked by the
    constraint validator.  ``kind`` is informational only (the merge engine
    does not coerce values).
    """

    name: str
    nullable: bool = True
    kind: str = "any"


@dataclass(frozen=True)
class ForeignKey:
    """A cross-table foreign key.

    ``columns`` are the child-table columns; ``ref_table`` / ``ref_columns``
    identify the parent table and its (business) key columns.  The referenced
    columns must be covered by a unique key (typically the parent business
    key).
    """

    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    name: str | None = None

    def constraint_id(self, table: str) -> str:
        cols = ",".join(self.columns)
        rcols = ",".join(self.ref_columns)
        return f"fk:{table}({cols})->{self.ref_table}({rcols})"


@dataclass(frozen=True)
class TableSchema:
    """Schema of one table in the published version queue."""

    name: str
    columns: tuple[ColumnSpec, ...] = ()
    #: Mutable business primary key columns (referenced by foreign keys).
    business_key: tuple[str, ...] = ()
    #: Explicit composite unique keys, each a tuple of column names.
    unique_keys: tuple[tuple[str, ...], ...] = ()
    foreign_keys: tuple[ForeignKey, ...] = ()

    def __post_init__(self) -> None:
        # Accept lists as well as tuples at the call site; tolerate a single
        # ColumnSpec being passed where a sequence was expected.
        columns = self.columns
        if isinstance(columns, ColumnSpec):
            columns = (columns,)
        object.__setattr__(self, "columns", tuple(columns))
        object.__setattr__(self, "business_key", tuple(self.business_key))
        object.__setattr__(self, "unique_keys", tuple(tuple(k) for k in self.unique_keys))
        object.__setattr__(self, "foreign_keys", tuple(self.foreign_keys))

        if not self.name:
            raise SchemaError("table name must not be empty")
        names = [c.name for c in self.columns]
        if len(names) != len(set(names)):
            raise SchemaError(f"table {self.name!r}: duplicate column names {names!r}")
        colset = set(names)
        for col in self.business_key:
            if col not in colset:
                raise SchemaError(
                    f"table {self.name!r}: business_key column {col!r} does not exist"
                )
        for key in self.unique_keys:
            if not key:
                raise SchemaError(f"table {self.name!r}: empty unique key declaration")
            for col in key:
                if col not in colset:
                    raise SchemaError(
                        f"table {self.name!r}: unique key {key!r} references unknown "
                        f"column {col!r}"
                    )
        for fk in self.foreign_keys:
            if not fk.columns or not fk.ref_columns:
                raise SchemaError(f"table {self.name!r}: foreign key must name columns")
            for col in fk.columns:
                if col not in colset:
                    raise SchemaError(
                        f"table {self.name!r}: foreign key references unknown column "
                        f"{col!r}"
                    )

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)

    def column(self, name: str) -> ColumnSpec:
        for col in self.columns:
            if col.name == name:
                return col
        raise SchemaError(f"table {self.name!r}: unknown column {name!r}")

    def unique_key_columns(self) -> list[tuple[str, ...]]:
        """All uniqueness-enforced column groups.

        Explicit ``unique_keys`` plus the implicit uniqueness of the mutable
        business primary key (deduplicated, declaration order preserved).
        """
        keys: list[tuple[str, ...]] = list(self.unique_keys)
        if self.business_key:
            bk = tuple(self.business_key)
            if bk not in keys:
                keys.append(bk)
        return keys

    def unique_constraint_ids(self) -> list[tuple[str, tuple[str, ...]]]:
        """Return ``(constraint_id, columns)`` for every unique check."""
        result: list[tuple[str, tuple[str, ...]]] = []
        for cols in self.unique_key_columns():
            cid = f"unique:{self.name}({','.join(cols)})"
            result.append((cid, cols))
        return result

    def validate_references(self, tables: Mapping[str, "TableSchema"]) -> None:
        """Validate foreign-key targets against the whole schema set."""
        for fk in self.foreign_keys:
            parent = tables.get(fk.ref_table)
            if parent is None:
                raise SchemaError(
                    f"table {self.name!r}: foreign key targets unknown table "
                    f"{fk.ref_table!r}"
                )
            parent_cols = set(parent.column_names)
            for col in fk.ref_columns:
                if col not in parent_cols:
                    raise SchemaError(
                        f"table {self.name!r}: FK targets {fk.ref_table!r} column "
                        f"{col!r} which does not exist"
                    )
            candidate_keys = {tuple(k) for k in parent.unique_key_columns()}
            if tuple(fk.ref_columns) not in candidate_keys:
                raise SchemaError(
                    f"table {self.name!r}: foreign key references "
                    f"{fk.ref_table}({','.join(fk.ref_columns)}) which is not a "
                    f"unique key / business key of that table"
                )


@dataclass(frozen=True)
class Schema:
    """The full version queue: an ordered collection of table schemas."""

    tables: tuple[TableSchema, ...] = ()

    def __post_init__(self) -> None:
        tables = tuple(self.tables)
        object.__setattr__(self, "tables", tables)
        names = [t.name for t in tables]
        if len(names) != len(set(names)):
            raise SchemaError(f"duplicate table names in schema: {names!r}")
        mapping = {t.name: t for t in tables}
        for table in tables:
            table.validate_references(mapping)

    @property
    def table_names(self) -> tuple[str, ...]:
        return tuple(t.name for t in self.tables)

    def table(self, name: str) -> TableSchema:
        for table in self.tables:
            if table.name == name:
                return table
        raise SchemaError(f"unknown table {name!r}; known: {self.table_names!r}")

    def __contains__(self, name: object) -> bool:
        return any(t.name == name for t in self.tables)


#: Native snapshot form: ``{table_name: {stable_rid: {column: value}}}``.
DatabaseLike = Mapping[str, Mapping[Any, Mapping[str, Any]]]


@dataclass
class Database:
    """A concrete set of table rows for one snapshot or candidate version.

    ``tables[table][stable_rid]`` is a mapping of schema column -> value.
    """

    tables: dict[str, dict[Any, dict[str, Any]]] = field(default_factory=dict)

    @classmethod
    def empty(cls, schema: Schema) -> "Database":
        return cls({name: {} for name in schema.table_names})

    def copy(self) -> "Database":
        return copy.deepcopy(self)

    def table(self, name: str) -> dict[Any, dict[str, Any]]:
        return self.tables.setdefault(name, {})


def normalize_database(
    data: DatabaseLike | Database,
    schema: Schema,
) -> Database:
    """Project raw snapshot data onto the declared schema.

    The returned :class:`Database` owns fresh row dicts; the caller's input
    mapping is never mutated.  Rows are projected to declared columns
    (missing columns become ``None``), which keeps comparison and constraint
    checking total.  Tables absent from the input are treated as empty.
    """
    if isinstance(data, Database):
        raw_tables = data.tables
    else:
        raw_tables = data

    normalized: dict[str, dict[Any, dict[str, Any]]] = {}
    raw_names = set(raw_tables.keys()) if hasattr(raw_tables, "keys") else set()
    unknown = raw_names - set(schema.table_names)
    if unknown:
        raise MergeInputError(
            f"input contains tables not declared in schema: {sorted(unknown)!r}"
        )

    for table_schema in schema.tables:
        name = table_schema.name
        raw_table = raw_tables.get(name, {}) if raw_tables is not None else {}
        if raw_table is None:
            raw_table = {}
        out_table: dict[Any, dict[str, Any]] = {}
        for rid, row in raw_table.items():
            if not isinstance(row, Mapping):
                raise MergeInputError(
                    f"table {name!r} row {rid!r}: expected a column mapping, "
                    f"got {type(row).__name__}"
                )
            projected = {col.name: row.get(col.name) for col in table_schema.columns}
            out_table[rid] = projected
        normalized[name] = out_table
    return Database(normalized)


def database_from_records(
    records: Mapping[str, Sequence[Mapping[str, Any]]],
    rid_key: str = RID_KEY,
) -> dict[str, dict[Any, dict[str, Any]]]:
    """Convert flat record lists ``{table: [{_rid: ..., col: ...}, ...]}``
    into the native nested snapshot form.

    The stable id is pulled out of the record under ``rid_key``; it is not
    treated as a business column.
    """
    result: dict[str, dict[Any, dict[str, Any]]] = {}
    for table, rows in records.items():
        table_map: dict[Any, dict[str, Any]] = {}
        for row in rows:
            if rid_key not in row:
                raise MergeInputError(
                    f"table {table!r} record is missing stable id key {rid_key!r}"
                )
            rid = row[rid_key]
            if rid in table_map:
                raise MergeInputError(
                    f"table {table!r}: duplicate stable row id {rid!r}"
                )
            table_map[rid] = {k: v for k, v in row.items() if k != rid_key}
        result[table] = table_map
    return result


def records_from_database(
    db: Database,
    rid_key: str = RID_KEY,
) -> dict[str, list[dict[str, Any]]]:
    """Serialize a :class:`Database` back to flat, JSON-friendly records."""
    out: dict[str, list[dict[str, Any]]] = {}
    for table, rows in db.tables.items():
        records: list[dict[str, Any]] = []
        for rid in sorted(rows, key=lambda r: str(r)):
            record = {rid_key: rid}
            record.update(rows[rid])
            records.append(record)
        out[table] = records
    return out
