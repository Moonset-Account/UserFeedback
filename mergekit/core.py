"""Unsat-core diagnosis for merge plans with no feasible combination.

When no assignment of the pending choices satisfies the whole-database
constraints, the module keeps the baseline snapshot and returns a compact,
*computed* explanation with two layers:

* ``minimal_constraint_core`` — an inclusion-minimal set of schema constraint
  declarations whose joint enforcement makes the merge formula unsatisfiable.
  It is found by exact deletion tests over the exhaustive assignment
  enumeration;
* ``constraint_items`` / ``change_items`` — the complete diagnostic set of
  every constraint violation observed across all combinations together with
  the concrete merged changes / conflict options that participate in them;
* ``evidence`` — representative violating assignments with full violation
  records.

All items are derived from violations actually produced by
:func:`mergekit.constraints.check_database`; there is no prose-only guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .constraints import Violation
from .merge import (
    ColumnMergeEntry,
    FixedEntry,
    MergePlan,
    RowChoiceEntry,
)


@dataclass(frozen=True)
class CoreConstraint:
    constraint_id: str
    kind: str
    table: str
    description: str
    declaration: dict[str, Any]
    #: Number of enumerated combinations in which this constraint is violated.
    violating_combinations: int = 0
    #: True if this declaration belongs to the inclusion-minimal unsat core.
    in_minimal_core: bool = False


@dataclass(frozen=True)
class CoreChange:
    change_id: str
    table: str
    rid: Any
    column: str | None
    description: str
    source: str
    baseline_value: Any = None
    merged_value: Any = None
    options: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class UnsatCore:
    summary: str
    minimal_constraint_core: tuple[CoreConstraint, ...]
    constraint_items: tuple[CoreConstraint, ...]
    change_items: tuple[CoreChange, ...]
    evidence: tuple[dict[str, Any], ...]
    assignments_examined: int

    def to_dict(self) -> dict[str, Any]:
        def constraint_dict(c: CoreConstraint) -> dict[str, Any]:
            return {
                "constraint_id": c.constraint_id,
                "kind": c.kind,
                "table": c.table,
                "description": c.description,
                "declaration": c.declaration,
                "violating_combinations": c.violating_combinations,
                "in_minimal_core": c.in_minimal_core,
            }

        return {
            "summary": self.summary,
            "minimal_constraint_core": [
                constraint_dict(c) for c in self.minimal_constraint_core
            ],
            "constraints": [constraint_dict(c) for c in self.constraint_items],
            "changes": [
                {
                    "change_id": c.change_id,
                    "table": c.table,
                    "rid": c.rid,
                    "column": c.column,
                    "description": c.description,
                    "source": c.source,
                    "baseline_value": c.baseline_value,
                    "merged_value": c.merged_value,
                    "options": list(c.options),
                }
                for c in self.change_items
            ],
            "evidence": list(self.evidence),
            "assignments_examined": self.assignments_examined,
        }


def _all_constraint_declarations(plan: MergePlan) -> list[tuple[str, dict[str, Any]]]:
    """Stable ordered list of every checkable constraint declaration."""
    decls: list[tuple[str, dict[str, Any]]] = []
    schema = plan.schema
    for ts in schema.tables:
        for col in ts.columns:
            if not col.nullable:
                cid = f"not_null:{ts.name}.{col.name}"
                decls.append((cid, {
                    "kind": "not_null", "table": ts.name, "column": col.name,
                    "description": f"{ts.name}.{col.name} NOT NULL",
                }))
        for cid, cols in ts.unique_constraint_ids():
            is_bk = tuple(cols) == tuple(ts.business_key) and bool(ts.business_key)
            decls.append((cid, {
                "kind": "unique", "table": ts.name, "columns": list(cols),
                "description": f"UNIQUE {ts.name}({','.join(cols)})"
                               + (" (business key)" if is_bk else ""),
            }))
        for fk in ts.foreign_keys:
            cid = fk.constraint_id(ts.name)
            decls.append((cid, {
                "kind": "foreign_key", "table": ts.name,
                "columns": list(fk.columns), "ref_table": fk.ref_table,
                "ref_columns": list(fk.ref_columns),
                "description": (f"FOREIGN KEY {ts.name}({','.join(fk.columns)}) "
                                f"REFERENCES {fk.ref_table}"
                                f"({','.join(fk.ref_columns)})"),
            }))
    return decls


def _change_items_for_violation(
    plan: MergePlan, violation: Violation,
) -> list[CoreChange]:
    """Map a violation's rows back to the concrete merge entries/changes."""
    items: list[CoreChange] = []
    table_plan = plan.tables.get(violation.table)
    if table_plan is None:  # pragma: no cover - defensive
        return items
    baseline_table = plan.base.tables.get(violation.table, {})
    table_columns = plan.schema.table(violation.table).column_names

    for rid in violation.rids:
        entry = table_plan.entry_for(rid)
        baseline_row = baseline_table.get(rid) or {}

        if isinstance(entry, FixedEntry):
            merged = entry.values
            changed_cols = [
                col for col in table_columns
                if baseline_row.get(col) != merged.get(col)
            ]
            merged_snapshot = {c: merged.get(c) for c in changed_cols}
            baseline_snapshot = {c: baseline_row.get(c) for c in changed_cols}
            if changed_cols:
                desc = (f"{violation.table} 稳定行 {rid!r}：合并自动带入的改动 "
                        f"{changed_cols} = {merged_snapshot}（基线值 "
                        f"{baseline_snapshot}，来源 {entry.provenance}）")
            else:
                desc = (f"{violation.table} 稳定行 {rid!r}：行内容与基线一致"
                        f"（{entry.provenance}），但与其他行/外键共同违反约束")
            items.append(CoreChange(
                change_id=f"change:{violation.table}:{rid}",
                table=violation.table, rid=rid,
                column=",".join(changed_cols) or None,
                description=desc,
                source=entry.provenance,
                baseline_value=baseline_snapshot or None,
                merged_value=merged_snapshot or None,
            ))

        elif isinstance(entry, ColumnMergeEntry):
            for conflict in entry.conflicts:
                base_value = (baseline_row.get(conflict.column)
                              if conflict.column is not None else None)
                options = tuple(
                    {"id": o.id, "source": o.source, "value": o.value}
                    for o in conflict.options
                )
                items.append(CoreChange(
                    change_id=f"conflict:{conflict.id}",
                    table=violation.table, rid=rid, column=conflict.column,
                    description=(f"待选项 {conflict.id}：列 {conflict.column!r} "
                                 f"基线值 {base_value!r}，可选取值 "
                                 f"{[o.value for o in conflict.options]!r}"),
                    source="conflict",
                    baseline_value=base_value,
                    options=options,
                ))

        elif isinstance(entry, RowChoiceEntry):
            conflict = entry.conflict
            options = tuple(
                {"id": o.id, "source": o.source, "deleted": o.deleted,
                 "value": o.value,
                 "row_values": dict(o.row_values) if o.row_values is not None else None}
                for o in conflict.options
            )
            items.append(CoreChange(
                change_id=f"conflict:{conflict.id}",
                table=violation.table, rid=rid, column=conflict.column,
                description=(f"行级待选项 {conflict.id}（{conflict.kind}）："
                             f"{[o.label for o in conflict.options]}"),
                source="conflict",
                options=options,
            ))
    return items


def extract_unsat_core(
    plan: MergePlan,
    leaf_records: list[tuple[dict[str, str], tuple[Violation, ...]]],
) -> UnsatCore:
    """Compute the minimal constraint core plus full diagnostic evidence."""
    declarations = _all_constraint_declarations(plan)
    all_cids = [cid for cid, _ in declarations]
    decl_map = dict(declarations)

    leaf_violation_sets = [
        {v.constraint_id for v in violations}
        for _, violations in leaf_records
    ]
    violation_counts: dict[str, int] = {cid: 0 for cid in all_cids}
    for violated in leaf_violation_sets:
        for cid in violated:
            violation_counts[cid] = violation_counts.get(cid, 0) + 1

    def feasible_under(enforced: set[str]) -> bool:
        """True if some combination violates none of the enforced cids."""
        for violated in leaf_violation_sets:
            if not (violated & enforced):
                return True
        return False

    # Deletion-based extraction of an inclusion-minimal unsat constraint set.
    core_cids: set[str] = set(all_cids)
    for cid in all_cids:
        trial = core_cids - {cid}
        if not feasible_under(trial):
            # Every combination still fails without this declaration: redundant.
            core_cids.discard(cid)

    def make_constraint(cid: str, *, in_core: bool) -> CoreConstraint:
        return CoreConstraint(
            constraint_id=cid,
            kind=decl_map[cid]["kind"],
            table=decl_map[cid]["table"],
            description=decl_map[cid]["description"],
            declaration=decl_map[cid],
            violating_combinations=violation_counts.get(cid, 0),
            in_minimal_core=in_core,
        )

    minimal_core = tuple(
        make_constraint(cid, in_core=True)
        for cid in all_cids if cid in core_cids
    )
    # Comprehensive diagnostic set: every declaration violated by >=1 combo.
    diagnostic_items = tuple(
        make_constraint(cid, in_core=(cid in core_cids))
        for cid in all_cids if violation_counts.get(cid, 0) > 0
    )

    # Link every observed violation to the merge changes it touches.
    change_map: dict[str, CoreChange] = {}
    evidence: list[dict[str, Any]] = []
    evidence_limit = 10
    evidence_seen: set[str] = set()

    for assignment, violations in leaf_records:
        if not violations:
            continue
        for violation in violations:
            for change in _change_items_for_violation(plan, violation):
                change_map.setdefault(change.change_id, change)

        sig = repr((tuple(sorted(assignment.items())),
                    tuple(sorted(v.constraint_id for v in violations))))
        if sig not in evidence_seen and len(evidence) < evidence_limit:
            evidence_seen.add(sig)
            evidence.append({
                "assignment": dict(assignment),
                "violations": [v.to_dict() for v in violations],
            })

    core_ids = [c.constraint_id for c in minimal_core]
    diag_ids = [c.constraint_id for c in diagnostic_items]
    change_ids = list(change_map)
    summary = (
        f"全部 {len(leaf_records)} 种冲突搭配均不满足全库约束；"
        f"最小互不相容约束核心为 "
        f"{', '.join(core_ids) if core_ids else '（空）'}；"
        f"全部观测到的冲突约束 {len(diag_ids)} 项"
        f"（{', '.join(diag_ids) if diag_ids else '无'}），"
        f"关联 {len(change_map)} 组改动/待选项"
        f"（{', '.join(change_ids) if change_ids else '无'}）。"
        f"原基线快照已保留，未发布任何合并版本。"
    )

    return UnsatCore(
        summary=summary,
        minimal_constraint_core=minimal_core,
        constraint_items=diagnostic_items,
        change_items=tuple(change_map.values()),
        evidence=tuple(evidence),
        assignments_examined=len(leaf_records),
    )
