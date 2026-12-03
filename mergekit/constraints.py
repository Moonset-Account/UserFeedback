"""Global constraint validation for a candidate merged database.

Three families from the task statement are checked *together* on the whole
multi-table candidate (the version queue is published atomically):

1. nullable declarations (``NOT NULL`` columns);
2. composite unique keys (explicit keys plus the implicit uniqueness of the
   mutable business primary key);
3. cross-table foreign keys addressed through business-key columns.

All violations are collected (never fail-fast) so the solver and the unsat
core can see every incompatibility of a candidate combination.

SQL NULL semantics are followed for uniqueness/FK comparison: a key carrying
``None`` is not matched against other keys; the corresponding ``NOT NULL``
declaration is reported separately.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import Database, Schema


@dataclass(frozen=True)
class Violation:
    """One constraint violation with enough locators to build an explanation."""

    kind: str  # "not_null" | "unique" | "foreign_key"
    constraint_id: str
    table: str
    message: str
    rids: tuple[Any, ...] = ()
    key_values: tuple[tuple[Any, ...], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "constraint_id": self.constraint_id,
            "table": self.table,
            "message": self.message,
            "rids": list(self.rids),
            "key_values": [list(k) for k in self.key_values],
        }


def check_database(schema: Schema, db: Database) -> list[Violation]:
    """Return every constraint violation found in ``db`` (empty == valid)."""
    violations: list[Violation] = []

    for table_schema in schema.tables:
        tname = table_schema.name
        rows = db.tables.get(tname, {})

        # 1) Nullable declarations --------------------------------------
        for col in table_schema.columns:
            if col.nullable:
                continue
            cid = f"not_null:{tname}.{col.name}"
            for rid, row in rows.items():
                if row.get(col.name) is None:
                    violations.append(Violation(
                        kind="not_null",
                        constraint_id=cid,
                        table=tname,
                        message=(f"列 {tname}.{col.name} 声明为 NOT NULL，"
                                 f"但稳定行 {rid!r} 的取值为 NULL"),
                        rids=(rid,),
                        key_values=((None,),),
                    ))

        # 2) Composite unique keys (and implicit business-key uniqueness)
        for cid, key_cols in table_schema.unique_constraint_ids():
            groups: dict[tuple[Any, ...], list[Any]] = {}
            for rid, row in rows.items():
                key = tuple(row.get(c) for c in key_cols)
                if any(value is None for value in key):
                    continue  # SQL: NULLs do not collide in unique indexes
                groups.setdefault(key, []).append(rid)
            for key, rids in groups.items():
                if len(rids) > 1:
                    violations.append(Violation(
                        kind="unique",
                        constraint_id=cid,
                        table=tname,
                        message=(f"复合唯一键 {cid} 被违反：键值 {key} 同时出现在 "
                                 f"稳定行 {[str(r) for r in rids]} 中"),
                        rids=tuple(rids),
                        key_values=(key,),
                    ))

        # 3) Cross-table foreign keys via business key columns -----------
        for fk in table_schema.foreign_keys:
            cid = fk.constraint_id(tname)
            parent_rows = db.tables.get(fk.ref_table, {})
            parent_keys = {
                tuple(prow.get(c) for c in fk.ref_columns)
                for prow in parent_rows.values()
            }
            for rid, row in rows.items():
                key = tuple(row.get(c) for c in fk.columns)
                if any(value is None for value in key):
                    continue  # SQL default MATCH SIMPLE: nullable FK skips
                if key not in parent_keys:
                    violations.append(Violation(
                        kind="foreign_key",
                        constraint_id=cid,
                        table=tname,
                        message=(f"外键 {cid} 被违反：{tname} 稳定行 {rid!r} "
                                 f"引用业务键 {key}，但 {fk.ref_table}"
                                 f"({','.join(fk.ref_columns)}) 中不存在该值；"
                                 f"当前父键集合为 "
                                 f"{sorted((str(k) for k in parent_keys), key=str)}"),
                        rids=(rid,),
                        key_values=(key,),
                    ))

    return violations


def is_valid(schema: Schema, db: Database) -> bool:
    return not check_database(schema, db)
