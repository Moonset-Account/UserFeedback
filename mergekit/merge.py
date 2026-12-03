"""Three-way merge of two writable branches from one baseline snapshot.

Merge identity is the **stable row id** (the nested mapping key).  Business
key columns are ordinary mergeable columns, so renaming a business key is a
normal column change whose global constraint consequences are evaluated later
by :mod:`mergekit.constraints` and :mod:`mergekit.solver`.

Merge rules (per stable row id)
-------------------------------
* Row absent from baseline and present on exactly one side -> inserted row,
  carried automatically.
* Row present in baseline:
  - neither side changed it                              -> baseline row;
  - exactly one side changed/removed it                   -> that outcome is
    carried automatically (single-side change);
  - both sides removed it                                 -> removed;
  - one side removed it, the other modified it           -> one
    ``delete_vs_update`` choice (delete vs keep update);
  - both sides modified it -> column-wise three-way merge:
      * one side changed a column        -> that value is taken;
      * both changed it to equal values -> that value is taken;
      * both changed it to different    -> one ``column_value`` choice whose
        two options are the left/right values.
* Row absent from baseline but inserted by both sides with different content
  under the same stable id -> one ``insert_collision`` row-level choice.

The module only builds a *plan* (deterministic merged facts plus decision
variables); candidate databases are assembled by :func:`build_candidate`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .model import Database, MergeKitError, Schema, normalize_database


# ---------------------------------------------------------------------------
# Decision / conflict data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Option:
    """One resolution value for a :class:`Conflict`."""

    id: str
    source: str  # "left" | "right" | "delete" ...
    label: str
    #: Chosen cell value for ``column_value`` conflicts.
    value: Any = None
    #: For row-level conflicts: True means the resolved row is absent.
    deleted: bool = False
    #: For row-level conflicts: the full row values to keep.
    row_values: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Conflict:
    """A single pending choice produced by the merge."""

    id: str
    table: str
    rid: Any
    #: ``column_value`` | ``delete_vs_update`` | ``insert_collision``
    kind: str
    title: str
    column: str | None = None
    options: tuple[Option, ...] = ()

    def option(self, option_id: str) -> Option:
        for opt in self.options:
            if opt.id == option_id:
                return opt
        raise KeyError(f"conflict {self.id!r} has no option {option_id!r}")

    @property
    def option_ids(self) -> tuple[str, ...]:
        return tuple(o.id for o in self.options)

    @property
    def is_column_conflict(self) -> bool:
        return self.kind == "column_value"


# ---------------------------------------------------------------------------
# Per-row plan entries
# ---------------------------------------------------------------------------


@dataclass
class FixedEntry:
    """A row whose merged state is fully determined."""

    rid: Any
    values: dict[str, Any]
    provenance: str


@dataclass
class ColumnMergeEntry:
    """A row assembled column-wise; ``conflicts`` are its open column choices.

    ``template`` holds the deterministically merged columns; every conflict
    column still carries its baseline value as a placeholder and is
    overwritten by :func:`build_candidate`.
    """

    rid: Any
    template: dict[str, Any]
    conflicts: tuple[Conflict, ...]
    provenance: str = "both_modified_column_merge"


@dataclass
class RowChoiceEntry:
    """A row whose whole presence/state is one pending choice."""

    rid: Any
    conflict: Conflict
    provenance: str = "row_level_choice"


TableEntry = FixedEntry | ColumnMergeEntry | RowChoiceEntry


@dataclass
class TablePlan:
    name: str
    entries: list[TableEntry] = field(default_factory=list)

    def entry_for(self, rid: Any) -> TableEntry | None:
        for entry in self.entries:
            if entry.rid == rid:
                return entry
        return None


@dataclass(frozen=True)
class ChangeRecord:
    """One atomic merge action, used for the change ledger and unsat cores."""

    table: str
    rid: Any
    column: str | None
    action: str
    source: str = ""
    old_value: Any = None
    new_value: Any = None
    left_value: Any = None
    right_value: Any = None


@dataclass
class MergePlan:
    schema: Schema
    base: Database
    left: Database
    right: Database
    tables: dict[str, TablePlan]
    conflicts: tuple[Conflict, ...]
    ledger: tuple[ChangeRecord, ...]

    def table_plan(self, name: str) -> TablePlan:
        return self.tables[name]

    def conflict(self, conflict_id: str) -> Conflict:
        for conflict in self.conflicts:
            if conflict.id == conflict_id:
                return conflict
        raise KeyError(f"unknown conflict id {conflict_id!r}")


# ---------------------------------------------------------------------------
# Merge construction
# ---------------------------------------------------------------------------


def _changed_columns(base_row: Mapping[str, Any], side_row: Mapping[str, Any],
                     columns: tuple[str, ...]) -> list[str]:
    return [c for c in columns if base_row.get(c) != side_row.get(c)]


def build_merge_plan(
    schema: Schema,
    baseline: Database | Mapping[str, Mapping[Any, Mapping[str, Any]]],
    left: Database | Mapping[str, Mapping[Any, Mapping[str, Any]]],
    right: Database | Mapping[str, Mapping[Any, Mapping[str, Any]]],
) -> MergePlan:
    """Compute the deterministic merge plan plus all pending conflicts."""
    base_db = normalize_database(baseline, schema)
    left_db = normalize_database(left, schema)
    right_db = normalize_database(right, schema)

    table_plans: dict[str, TablePlan] = {}
    conflicts: list[Conflict] = []
    ledger: list[ChangeRecord] = []
    used_ids: set[str] = set()

    def new_conflict_id(raw_id: str) -> str:
        cid = raw_id
        suffix = 2
        while cid in used_ids:
            cid = f"{raw_id}#{suffix}"
            suffix += 1
        used_ids.add(cid)
        return cid

    for table_schema in schema.tables:
        tname = table_schema.name
        columns = table_schema.column_names
        btab = base_db.tables.get(tname, {})
        ltab = left_db.tables.get(tname, {})
        rtab = right_db.tables.get(tname, {})
        tplan = TablePlan(name=tname)

        rids = sorted(
            set(btab) | set(ltab) | set(rtab),
            key=lambda rid: str(rid),
        )

        for rid in rids:
            in_b = rid in btab
            in_l = rid in ltab
            in_r = rid in rtab
            b_row = btab.get(rid)
            l_row = ltab.get(rid)
            r_row = rtab.get(rid)

            # ---- row inserted outside the baseline ---------------------
            if not in_b:
                if in_l and in_r:
                    if dict(l_row) == dict(r_row):
                        tplan.entries.append(
                            FixedEntry(rid, dict(l_row), "both_inserted_identical")
                        )
                        ledger.append(ChangeRecord(
                            tname, rid, None, "insert", "both", new_value=dict(l_row)))
                    else:
                        cid = new_conflict_id(f"{tname}.{rid}#insert")
                        conflict = Conflict(
                            id=cid, table=tname, rid=rid,
                            kind="insert_collision",
                            title=f"表 {tname} 稳定行 {rid} 被两边同时插入但内容不同",
                            options=(
                                Option("left", "left", "保留左侧插入的行",
                                       row_values=dict(l_row)),
                                Option("right", "right", "保留右侧插入的行",
                                       row_values=dict(r_row)),
                            ),
                        )
                        conflicts.append(conflict)
                        tplan.entries.append(RowChoiceEntry(rid, conflict))
                        ledger.append(ChangeRecord(
                            tname, rid, None, "conflict_insert_collision",
                            left_value=dict(l_row), right_value=dict(r_row)))
                elif in_l:
                    tplan.entries.append(FixedEntry(rid, dict(l_row), "left_insert"))
                    ledger.append(ChangeRecord(
                        tname, rid, None, "insert", "left", new_value=dict(l_row)))
                else:  # in_r
                    tplan.entries.append(FixedEntry(rid, dict(r_row), "right_insert"))
                    ledger.append(ChangeRecord(
                        tname, rid, None, "insert", "right", new_value=dict(r_row)))
                continue

            # ---- baseline row exists -----------------------------------
            assert b_row is not None

            # Both branches deleted the row.
            if not in_l and not in_r:
                ledger.append(ChangeRecord(
                    tname, rid, None, "delete", "both", old_value=dict(b_row)))
                continue

            # Exactly one side deleted; inspect the other side.
            if not in_l or not in_r:
                deleting_side = "left" if not in_l else "right"
                keeping_side = "right" if deleting_side == "left" else "left"
                keep_row = r_row if keeping_side == "right" else l_row
                assert keep_row is not None
                changed = _changed_columns(b_row, keep_row, columns)

                if not changed:
                    # The non-deleting side left the row exactly as baseline:
                    # the deletion is the only single-side change.
                    ledger.append(ChangeRecord(
                        tname, rid, None, "auto_delete", deleting_side,
                        old_value=dict(b_row)))
                    continue

                cid = new_conflict_id(f"{tname}.{rid}#delete-update")
                delete_option = Option(
                    id="delete", source=deleting_side,
                    label=f"接受{_side_cn(deleting_side)}的删除（行不存在）",
                    deleted=True,
                )
                update_option = Option(
                    id="update", source=keeping_side,
                    label=f"保留{_side_cn(keeping_side)}对该行的修改",
                    row_values=dict(keep_row),
                )
                conflict = Conflict(
                    id=cid, table=tname, rid=rid,
                    kind="delete_vs_update",
                    title=(f"表 {tname} 稳定行 {rid}：{_side_cn(deleting_side)}删除了该行，"
                           f"{_side_cn(keeping_side)}修改了列 {changed!r}"),
                    options=(delete_option, update_option),
                )
                conflicts.append(conflict)
                tplan.entries.append(RowChoiceEntry(rid, conflict))
                ledger.append(ChangeRecord(
                    tname, rid, None, "conflict_delete_vs_update",
                    source=f"delete:{deleting_side},update:{keeping_side}",
                    old_value=dict(b_row), new_value=dict(keep_row)))
                continue

            # ---- Both sides still have the row: column-wise merge ------
            assert l_row is not None and r_row is not None
            left_changed = _changed_columns(b_row, l_row, columns)
            right_changed = _changed_columns(b_row, r_row, columns)

            if not left_changed and not right_changed:
                tplan.entries.append(FixedEntry(rid, dict(b_row), "baseline_unchanged"))
                continue

            if left_changed and not right_changed:
                tplan.entries.append(
                    FixedEntry(rid, dict(l_row), "left_only_change"))
                for col in left_changed:
                    ledger.append(ChangeRecord(
                        tname, rid, col, "auto_take_left", "left",
                        old_value=b_row[col], new_value=l_row[col]))
                continue

            if right_changed and not left_changed:
                tplan.entries.append(
                    FixedEntry(rid, dict(r_row), "right_only_change"))
                for col in right_changed:
                    ledger.append(ChangeRecord(
                        tname, rid, col, "auto_take_right", "right",
                        old_value=b_row[col], new_value=r_row[col]))
                continue

            # Both sides modified the row: merge column by column.
            template: dict[str, Any] = {}
            row_conflicts: list[Conflict] = []
            for col in columns:
                bv = b_row[col]
                lv = l_row[col]
                rv = r_row[col]
                lc = lv != bv
                rc = rv != bv
                if not lc and not rc:
                    template[col] = bv
                elif lc and not rc:
                    template[col] = lv
                    ledger.append(ChangeRecord(
                        tname, rid, col, "column_merge_take_left", "left",
                        old_value=bv, new_value=lv))
                elif rc and not lc:
                    template[col] = rv
                    ledger.append(ChangeRecord(
                        tname, rid, col, "column_merge_take_right", "right",
                        old_value=bv, new_value=rv))
                elif lv == rv:
                    template[col] = lv
                    ledger.append(ChangeRecord(
                        tname, rid, col, "column_merge_same_value", "both",
                        old_value=bv, new_value=lv))
                else:
                    cid = new_conflict_id(f"{tname}.{rid}.{col}")
                    conflict = Conflict(
                        id=cid, table=tname, rid=rid, kind="column_value",
                        title=(f"表 {tname} 行 {rid} 的列 {col!r}："
                               f"左侧取值 {lv!r}，右侧取值 {rv!r}"),
                        column=col,
                        options=(
                            Option("left", "left", f"左侧值 {lv!r}", value=lv),
                            Option("right", "right", f"右侧值 {rv!r}", value=rv),
                        ),
                    )
                    row_conflicts.append(conflict)
                    conflicts.append(conflict)
                    template[col] = bv  # placeholder, always overwritten
                    ledger.append(ChangeRecord(
                        tname, rid, col, "conflict_column_value", "both",
                        old_value=bv, left_value=lv, right_value=rv))

            if row_conflicts:
                tplan.entries.append(
                    ColumnMergeEntry(rid, template, tuple(row_conflicts)))
            else:
                tplan.entries.append(
                    FixedEntry(rid, template, "both_modified_columns_merged"))

        table_plans[tname] = tplan

    return MergePlan(
        schema=schema,
        base=base_db,
        left=left_db,
        right=right_db,
        tables=table_plans,
        conflicts=tuple(conflicts),
        ledger=tuple(ledger),
    )


def _side_cn(side: str) -> str:
    return {"left": "左分支", "right": "右分支", "both": "两边"}.get(side, side)


# ---------------------------------------------------------------------------
# Candidate assembly from a complete conflict assignment
# ---------------------------------------------------------------------------


def build_candidate(
    plan: MergePlan,
    assignment: Mapping[str, str],
) -> Database:
    """Assemble one complete candidate database for a conflict assignment.

    ``assignment`` maps every conflict id to an option id.  The returned
    database is a fresh structure; the plan is never mutated.
    """
    db = Database.empty(plan.schema)
    for table_schema in plan.schema.tables:
        tname = table_schema.name
        out_table: dict[Any, dict[str, Any]] = {}
        tplan = plan.tables[tname]
        for entry in tplan.entries:
            if isinstance(entry, FixedEntry):
                out_table[entry.rid] = dict(entry.values)
            elif isinstance(entry, ColumnMergeEntry):
                row = dict(entry.template)
                for conflict in entry.conflicts:
                    option_id = assignment[conflict.id]
                    option = conflict.option(option_id)
                    if conflict.column is None:  # pragma: no cover - defensive
                        raise MergeKitError("column conflict lacks column")
                    row[conflict.column] = option.value
                out_table[entry.rid] = row
            elif isinstance(entry, RowChoiceEntry):
                conflict = entry.conflict
                option = conflict.option(assignment[conflict.id])
                if option.deleted:
                    continue
                if option.row_values is None:  # pragma: no cover - defensive
                    raise MergeKitError(
                        f"row-level conflict {conflict.id} option has no row values")
                out_table[entry.rid] = dict(option.row_values)
            else:  # pragma: no cover - defensive
                raise MergeKitError(f"unknown plan entry {entry!r}")
        db.tables[tname] = out_table
    return db
