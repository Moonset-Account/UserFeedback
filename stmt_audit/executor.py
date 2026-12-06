"""A small transaction executor with statement-level transition tables.

Semantics implemented here (one statement = one transaction boundary):

1. User operations (``Update`` / ``Delete``) are applied to a private working
   copy of the database.
2. Parent business-key renames are cascaded to the child foreign key.  Each
   child row's FK is resolved in the statement-start key space (the snapshot a
   statement reads) to the parent row it references, and that parent row's
   end-of-statement key is written into the child.  So one statement may
   rename a key several times, or swap two parent keys, and child rows still
   end up referencing the right parent row.
3. All unique and foreign-key constraints are checked once, on the final
   state of the statement.
4. If any check fails, the working copy is discarded, no transition table
   notification is published, and the next statement starts from the
   original state.  Only a committed statement produces
   :class:`~stmt_audit.model.TableTransition` objects.

A row that is both user-modified and touched by the cascade appears exactly
once in the transition table, aligned on both sides by its stable row id.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping

from .model import (
    ConstraintViolation,
    Delete,
    RowChange,
    RowImage,
    StatementResult,
    StateSnapshot,
    Table,
    TableConfigError,
    TableTransition,
    Update,
)

__all__ = ["Database"]


class _Row:
    """Mutable row inside a working copy; ``causes`` tracks how it was touched."""

    __slots__ = ("values", "causes")

    def __init__(self, values: Mapping[str, object], causes: Iterable[str] = ()) -> None:
        self.values = {column: copy.deepcopy(value) for column, value in values.items()}
        self.causes = set(causes)

    def clone(self) -> "_Row":
        return _Row(self.values, self.causes)


class Database:
    """Two-table (parent + child) executor with per-statement audit output.

    Parameters
    ----------
    parent:
        Parent table schema.  ``key_columns`` is its mutable business primary
        key and is declared unique.
    child:
        Child table schema built with :meth:`Table.child_of` (or configured
        with ``parent=`` / ``foreign_key=``).  Its foreign key must reference
        exactly ``parent.key_columns``.
    rows:
        Initial committed rows.  Either ``{table_name: {row_id: {column:
        value}}}`` or ``{Table: {row_id: {...}}}``; a list of row dicts that
        itself contains the table's ``row_id_column`` is also accepted.  Every
        declared business column must be supplied; the row id must be stable
        and hashable.

    Raises :class:`TableConfigError` if the schema is malformed or the initial
    rows do not describe a consistent database.
    """

    def __init__(
        self,
        parent: Table,
        child: Table,
        *,
        rows: Mapping[object, object] | None = None,
    ) -> None:
        if not isinstance(parent, Table) or not isinstance(child, Table):
            raise TableConfigError("parent and child must be Table instances")
        if child.foreign_key is None or child.parent is None:
            raise TableConfigError(
                "child must declare foreign_key and parent (see Table.child_of)"
            )
        if child.parent.name != parent.name:
            raise TableConfigError("child.parent does not match the given parent table")
        if parent.name == child.name:
            raise TableConfigError("parent and child must have distinct names")
        if parent.foreign_key is not None:
            raise TableConfigError("the parent table must not itself have a foreign key")

        self._tables: tuple[Table, Table] = (parent, child)
        self._by_name = {parent.name: parent, child.name: child}
        self._version = 0
        self._statement_counter = 0
        self._state: dict[str, dict[object, _Row]] = {
            parent.name: self._load_rows(parent, self._rows_for(parent, rows)),
            child.name: self._load_rows(child, self._rows_for(child, rows)),
        }
        self._validate_initial_state()

    # ------------------------------------------------------------------ setup

    @property
    def parent(self) -> Table:
        return self._tables[0]

    @property
    def child(self) -> Table:
        return self._tables[1]

    @property
    def tables(self) -> tuple[Table, Table]:
        return self._tables

    @property
    def version(self) -> int:
        """Number of committed statements so far."""
        return self._version

    def table(self, name: str) -> Table:
        try:
            return self._by_name[name]
        except KeyError:
            raise KeyError(f"unknown table {name!r}") from None

    def _rows_for(self, table: Table, rows: object) -> object:
        if rows is None:
            return {}
        if not isinstance(rows, Mapping):
            raise TableConfigError("rows must be a mapping keyed by table or table name")
        if table in rows:
            # ``Table`` is hashable by identity (eq=False).
            return rows[table]
        for key, value in rows.items():
            if isinstance(key, str) and key == table.name:
                return value
            if isinstance(key, Table) and key.name == table.name:
                return value
        return {}

    def _load_rows(self, table: Table, raw: object) -> dict[object, _Row]:
        loaded: dict[object, _Row] = {}
        if raw is None:
            return loaded

        if isinstance(raw, Mapping):
            items = list(raw.items())
            for row_id, values in items:
                self._check_row_id(row_id)
                values = self._check_row_values(table, values)
                if row_id in loaded:
                    raise TableConfigError(
                        f"{table.name}: duplicate initial row id {row_id!r}"
                    )
                loaded[row_id] = _Row(values)
            return loaded

        if isinstance(raw, Iterable) and not isinstance(raw, (str, bytes)):
            for values in raw:
                if not isinstance(values, Mapping):
                    raise TableConfigError(
                        f"{table.name}: initial rows must be mappings or row dicts"
                    )
                if table.row_id_column not in values:
                    raise TableConfigError(
                        f"{table.name}: row dict is missing {table.row_id_column!r}"
                    )
                row_id = values[table.row_id_column]
                self._check_row_id(row_id)
                data = {k: v for k, v in values.items() if k != table.row_id_column}
                data = self._check_row_values(table, data)
                if row_id in loaded:
                    raise TableConfigError(
                        f"{table.name}: duplicate initial row id {row_id!r}"
                    )
                loaded[row_id] = _Row(data)
            return loaded

        raise TableConfigError(
            f"{table.name}: initial rows must be a mapping of row id to row or a row list"
        )

    @staticmethod
    def _check_row_id(row_id: object) -> None:
        if not isinstance(row_id, (str, int)) or isinstance(row_id, bool):
            raise TableConfigError(
                f"row ids must be hashable str or int values, got {row_id!r}"
            )

    @staticmethod
    def _check_row_values(table: Table, values: object) -> dict[str, object]:
        if not isinstance(values, Mapping):
            raise TableConfigError(
                f"{table.name}: row values must be a mapping of column to value"
            )
        extra = sorted(set(values) - set(table.columns))
        if extra:
            raise TableConfigError(
                f"{table.name}: unknown columns in initial row {extra!r}"
            )
        missing = sorted(set(table.columns) - set(values))
        if missing:
            raise TableConfigError(
                f"{table.name}: initial rows are missing columns {missing!r}"
            )
        return dict(values)

    def _validate_initial_state(self) -> None:
        violations = self._check_constraints(self._state)
        if violations:
            detail = "; ".join(str(violation) for violation in violations)
            raise TableConfigError(f"initial rows violate constraints: {detail}")

    # -------------------------------------------------------------- execution

    def execute(
        self,
        operations: object,
        *,
        statement_id: str | None = None,
    ) -> StatementResult:
        """Run one statement atomically and return its audit result.

        ``operations`` is a single :class:`Update`/:class:`Delete` or an
        iterable of them.  The statement either commits as a whole (all
        operations and cascades applied, transitions published) or fails as a
        whole (no state change, empty ``transitions``).
        """

        ops = self._normalize_operations(operations)
        if statement_id is None:
            self._statement_counter += 1
            statement_id = f"stmt-{self._statement_counter}"
        elif not isinstance(statement_id, str) or not statement_id:
            raise ValueError("statement_id must be a non-empty string")

        before_version = self._version
        working = {
            name: {row_id: row.clone() for row_id, row in rows.items()}
            for name, rows in self._state.items()
        }
        violations: list[ConstraintViolation] = []
        touched: dict[str, dict[object, set[str]]] = {
            self.parent.name: {},
            self.child.name: {},
        }

        self._apply_user_operations(ops, working, touched, violations)
        self._cascade_parent_key_renames(working, touched, violations)

        if not violations:
            violations.extend(self._check_constraints(working))

        if violations:
            # The pending transition-table notifications live only inside
            # ``working``/``touched``; they are dropped here together with the
            # two-table row changes, so nothing is published for this statement.
            return StatementResult(
                statement_id=statement_id,
                committed=False,
                before_version=before_version,
                after_version=before_version,
                transitions={},
                violations=tuple(violations),
            )

        pending = self._build_transitions(working, touched)
        # Publish point: state and version change only after the checks passed,
        # and the pending notifications are released in the same step.
        self._state = working
        self._version = before_version + 1
        return StatementResult(
            statement_id=statement_id,
            committed=True,
            before_version=before_version,
            after_version=self._version,
            transitions=pending,
            violations=(),
        )

    #: Convenience alias with a more explicit name.
    execute_statement = execute

    @staticmethod
    def _normalize_operations(operations: object) -> list[object]:
        if isinstance(operations, (Update, Delete)):
            return [operations]
        if isinstance(operations, (str, bytes)) or not isinstance(
            operations, Iterable
        ):
            return [operations]
        return list(operations)

    def _resolve_table(self, spec: object) -> Table | None:
        if isinstance(spec, Table):
            return self._by_name.get(spec.name)
        if isinstance(spec, str):
            return self._by_name.get(spec)
        return None

    def _apply_user_operations(
        self,
        ops: list[object],
        working: dict[str, dict[object, _Row]],
        touched: dict[str, dict[object, set[str]]],
        violations: list[ConstraintViolation],
    ) -> None:
        for op in ops:
            table = self._resolve_table(getattr(op, "table", None))
            if table is None:
                violations.append(
                    ConstraintViolation(
                        kind="INVALID_OPERATION",
                        table=str(getattr(op, "table", "")),
                        columns=(),
                        row_ids=(getattr(op, "row_id", None),),
                        key=None,
                        detail=f"unknown table {getattr(op, 'table', None)!r}",
                    )
                )
                continue

            rows = working[table.name]
            row_id = getattr(op, "row_id", None)
            row = rows.get(row_id)
            if row is None:
                detail = (
                    "row does not exist"
                    if not _hashable(row_id)
                    else "row does not exist or was already deleted in this statement"
                )
                violations.append(
                    ConstraintViolation(
                        kind="INVALID_OPERATION",
                        table=table.name,
                        columns=(),
                        row_ids=(row_id,) if _hashable(row_id) else (),
                        key=None,
                        detail=f"{type(op).__name__} on row {row_id!r}: {detail}",
                    )
                )
                continue

            if isinstance(op, Update):
                self._apply_update(table, op, row, touched[table.name], violations)
            elif isinstance(op, Delete):
                del rows[row_id]
                touched[table.name].setdefault(row_id, set()).add("user")
            else:  # pragma: no cover - guarded by _normalize_operations users
                violations.append(
                    ConstraintViolation(
                        kind="INVALID_OPERATION",
                        table=table.name,
                        columns=(),
                        row_ids=(row_id,) if _hashable(row_id) else (),
                        key=None,
                        detail=f"unsupported operation {type(op).__name__}",
                    )
                )

    def _apply_update(
        self,
        table: Table,
        op: Update,
        row: _Row,
        table_touched: dict[object, set[str]],
        violations: list[ConstraintViolation],
    ) -> None:
        row_id = op.row_id
        bad_columns = [
            column
            for column in op.values
            if not isinstance(column, str) or column not in table.columns
        ]
        if bad_columns:
            violations.append(
                ConstraintViolation(
                    kind="INVALID_OPERATION",
                    table=table.name,
                    columns=tuple(str(column) for column in bad_columns),
                    row_ids=(row_id,),
                    key=None,
                    detail=f"unknown or non-business columns {bad_columns!r}",
                )
            )
            return
        for column, value in op.values.items():
            row.values[column] = copy.deepcopy(value)
        table_touched.setdefault(row_id, set()).add("user")

    # ----------------------------------------------------------------- cascade

    def _cascade_parent_key_renames(
        self,
        working: dict[str, dict[object, _Row]],
        touched: dict[str, dict[object, set[str]]],
        violations: list[ConstraintViolation],
    ) -> None:
        parent = self.parent
        child = self.child
        fk = child.foreign_key
        assert fk is not None  # guaranteed by __init__

        start_parent_rows = self._state[parent.name]
        end_parent_rows = working[parent.name]

        # Statement-start key space -> owning parent row id.
        start_parent_keys: dict[tuple[object, ...], object] = {}
        for row_id, start_row in start_parent_rows.items():
            key = _key_tuple(start_row.values, parent.key_columns)
            if key is None or not _hashable(key):
                violations.append(
                    ConstraintViolation(
                        kind="INVALID_OPERATION",
                        table=parent.name,
                        columns=parent.key_columns,
                        row_ids=(row_id,),
                        key=None,
                        detail="key values must be hashable",
                    )
                )
                continue
            start_parent_keys.setdefault(key, row_id)

        # Resolve each surviving child row against the parent rows as they were
        # at statement start, then follow that parent row to its
        # end-of-statement key.  This decouples the cascade from value
        # coincidence:
        #   * a swap (K1 -> K2, K2 -> K1) maps each child to the row it already
        #     pointed at, and each remap is computed once from the start image;
        #   * a chain of renames on one parent row collapses to its final key;
        #   * a child the user explicitly re-pointed to a start-state key is
        #     interpreted in the same start-state key space (a statement reads
        #     the pre-statement snapshot), then follows that parent row.
        plans: list[tuple[object, _Row, tuple[object, ...]]] = []
        for row_id, row in working[child.name].items():
            current = _key_tuple(row.values, fk.child_columns)
            if current is None or not _hashable(current):
                continue
            pointed_parent = start_parent_keys.get(current)
            if pointed_parent is None:
                # Names no statement-start parent: either a key that only exists
                # after this statement, or an orphan the FK check will reject.
                continue
            end_row = end_parent_rows.get(pointed_parent)
            if end_row is None:
                continue  # parent deleted here; end-of-statement FK check reports it
            target = _key_tuple(end_row.values, parent.key_columns)
            if target is None or target == current:
                continue
            plans.append((row_id, row, target))

        for row_id, row, target in plans:
            for column, value in zip(fk.child_columns, target):
                row.values[column] = copy.deepcopy(value)
            touched[child.name].setdefault(row_id, set()).add("cascade")

    # ------------------------------------------------------------- constraints

    def _check_constraints(
        self,
        state: dict[str, dict[object, _Row]],
    ) -> list[ConstraintViolation]:
        violations: list[ConstraintViolation] = []

        for table in self._tables:
            unique_sets = (table.key_columns, *table.unique_columns)
            for columns in unique_sets:
                groups: dict[tuple[object, ...], list[object]] = {}
                unhashable: list[object] = []
                for row_id, row in state[table.name].items():
                    key = _key_tuple(row.values, columns)
                    if key is None or not _hashable(key):
                        unhashable.append(row_id)
                        continue
                    groups.setdefault(key, []).append(row_id)
                for row_id in unhashable:
                    violations.append(
                        ConstraintViolation(
                            kind="UNIQUE",
                            table=table.name,
                            columns=tuple(columns),
                            row_ids=(row_id,),
                            key=None,
                            detail="key values must be hashable to be compared for uniqueness",
                        )
                    )
                for key, row_ids in groups.items():
                    if len(row_ids) > 1:
                        violations.append(
                            ConstraintViolation(
                                kind="UNIQUE",
                                table=table.name,
                                columns=tuple(columns),
                                row_ids=tuple(_sort_row_ids(row_ids)),
                                key=key,
                                detail=(
                                    "duplicate key value "
                                    f"{_render_key(key)} for row ids {_render_ids(row_ids)}"
                                ),
                            )
                        )

        parent = self.parent
        child = self.child
        fk = child.foreign_key
        assert fk is not None

        parent_keys: dict[tuple[object, ...], object] = {}
        for row_id, row in state[parent.name].items():
            key = _key_tuple(row.values, parent.key_columns)
            if key is None or not _hashable(key):
                continue
            parent_keys.setdefault(key, row_id)

        orphan_groups: dict[tuple[object, ...], list[object]] = {}
        unhashable: list[object] = []
        for row_id, row in state[child.name].items():
            key = _key_tuple(row.values, fk.child_columns)
            if key is None or not _hashable(key):
                unhashable.append(row_id)
                continue
            if key not in parent_keys:
                orphan_groups.setdefault(key, []).append(row_id)

        for key, row_ids in sorted(orphan_groups.items(), key=lambda item: repr(item[0])):
            violations.append(
                ConstraintViolation(
                    kind="FOREIGN_KEY",
                    table=child.name,
                    columns=tuple(fk.child_columns),
                    row_ids=tuple(_sort_row_ids(row_ids)),
                    key=key,
                    detail=(
                        f"foreign key {_render_key(key)} does not reference any "
                        f"{parent.name}.{', '.join(parent.key_columns)} value"
                    ),
                )
            )
        for row_id in _sort_row_ids(unhashable):
            violations.append(
                ConstraintViolation(
                    kind="FOREIGN_KEY",
                    table=child.name,
                    columns=tuple(fk.child_columns),
                    row_ids=(row_id,),
                    key=None,
                    detail="foreign key values must be hashable",
                )
            )
        return violations

    # ------------------------------------------------------------- transitions

    def _build_transitions(
        self,
        working: dict[str, dict[object, _Row]],
        touched: dict[str, dict[object, set[str]]],
    ) -> dict[str, TableTransition]:
        transitions: dict[str, TableTransition] = {}
        for table in self._tables:
            start_rows = self._state[table.name]
            end_rows = working[table.name]
            changes: list[RowChange] = []
            before_images: dict[object, RowImage] = {}
            after_images: dict[object, RowImage] = {}
            row_ids: list[object] = []
            for row_id, causes in touched[table.name].items():
                start_row = start_rows.get(row_id)
                end_row = end_rows.get(row_id)
                before = (
                    None
                    if start_row is None
                    else _image(table.name, row_id, start_row.values)
                )
                after = (
                    None if end_row is None else _image(table.name, row_id, end_row.values)
                )
                if before is None and after is None:  # pragma: no cover - defensive
                    continue
                # Rows "actually affected" are rows whose state differs between
                # statement start and end.  An operation whose net effect over
                # the whole statement is zero (set X, then set it back) is not
                # a change and is left out of the transition table.
                if (
                    before is not None
                    and after is not None
                    and before.values == after.values
                ):
                    continue
                if before is not None:
                    before_images[row_id] = before
                if after is not None:
                    after_images[row_id] = after
                row_ids.append(row_id)
                changes.append(
                    RowChange(
                        row_id=row_id,
                        before=before,
                        after=after,
                        causes=frozenset(causes),
                    )
                )
            transitions[table.name] = TableTransition(
                table=table.name,
                changes=tuple(changes),
                before=before_images,
                after=after_images,
                row_ids=tuple(row_ids),
            )
        return transitions

    # ------------------------------------------------------------------ reading

    def snapshot(self) -> StateSnapshot:
        """A deep, read-only copy of the committed state between statements."""
        return StateSnapshot(
            version=self._version,
            tables={
                name: {
                    row_id: _image(name, row_id, row.values)
                    for row_id, row in rows.items()
                }
                for name, rows in self._state.items()
            },
        )

    def rows(self, table: str | Table) -> dict[object, RowImage]:
        """Committed row images of one table, keyed by stable row id."""
        name = self._table_name(table)
        return {
            row_id: _image(name, row_id, row.values)
            for row_id, row in self._state[name].items()
        }

    def row(self, table: str | Table, row_id: object) -> RowImage | None:
        name = self._table_name(table)
        row = self._state[name].get(row_id)
        return None if row is None else _image(name, row_id, row.values)

    def _table_name(self, table: str | Table) -> str:
        name = table.name if isinstance(table, Table) else table
        if not isinstance(name, str) or name not in self._state:
            raise KeyError(f"unknown table {name!r}")
        return name

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return (
            f"Database(parent={self.parent.name!r}, child={self.child.name!r}, "
            f"version={self._version})"
        )


# ----------------------------------------------------------------- utils


def _key_tuple(values: Mapping[str, object], columns: Iterable[str]) -> tuple[object, ...] | None:
    try:
        return tuple(values[column] for column in columns)
    except KeyError:  # pragma: no cover - rows are validated to be complete
        return None


def _hashable(value: object) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _image(table: str, row_id: object, values: Mapping[str, object]) -> RowImage:
    return RowImage(
        table=table,
        row_id=row_id,
        values={column: copy.deepcopy(value) for column, value in values.items()},
    )


def _sort_row_ids(row_ids: Iterable[object]) -> list[object]:
    return sorted(row_ids, key=lambda rid: (type(rid).__name__, str(rid)))


def _render_ids(row_ids: Iterable[object]) -> str:
    return ", ".join(repr(row_id) for row_id in _sort_row_ids(row_ids))


def _render_key(key: tuple[object, ...]) -> str:
    return repr(tuple(key))
