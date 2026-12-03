#!/usr/bin/env python3
"""Local synthetic end-to-end demo for mergekit.

Scenarios (all data is synthetic, no network access):

1. The required interleaving check: two local conflicts each with exactly two
   options; four combinations exist, but exactly one satisfies the composite
   unique key + business-key foreign key + NOT NULL declarations.
2. A no-solution case: a one-sided auto-carried change breaks a foreign key;
   the report keeps the baseline snapshot and returns an unsat core.

Run:  python3 -I examples/canonical_demo.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from mergekit import (  # noqa: E402
    ColumnSpec,
    ForeignKey,
    Schema,
    TableSchema,
    merge_branches,
    render_report,
)


def canonical_schema() -> Schema:
    return Schema((
        TableSchema(
            name="department",
            columns=(
                ColumnSpec("dcode", nullable=False),
                ColumnSpec("dname", nullable=True),
            ),
            business_key=("dcode",),
        ),
        TableSchema(
            name="employee",
            columns=(
                ColumnSpec("eno", nullable=False),
                ColumnSpec("dcode", nullable=False),
                ColumnSpec("tag", nullable=False),
                ColumnSpec("ename", nullable=True),
            ),
            business_key=("eno",),
            unique_keys=(("dcode", "tag"),),
            foreign_keys=(
                ForeignKey(
                    columns=("dcode",),
                    ref_table="department",
                    ref_columns=("dcode",),
                ),
            ),
        ),
    ))


def canonical_snapshots() -> tuple[dict, dict, dict]:
    baseline = {
        "department": {
            "D1": {"dcode": "D0", "dname": "Engineering"},
            "D2": {"dcode": "A", "dname": "Sales"},
        },
        "employee": {
            "E1": {"eno": "E1", "dcode": "D0", "tag": "T", "ename": "Alice"},
            "E2": {"eno": "E2", "dcode": "A", "tag": "T", "ename": "Bob"},
        },
    }
    left = {
        "department": {
            # left renames D1 business code D0 -> A (collides with D2's A)
            "D1": {"dcode": "A", "dname": "Engineering"},
            "D2": {"dcode": "A", "dname": "Sales"},
        },
        "employee": {
            # left repoints E1 to A (collides with E2's (A, T) composite key)
            "E1": {"eno": "E1", "dcode": "A", "tag": "T", "ename": "Alice"},
            "E2": {"eno": "E2", "dcode": "A", "tag": "T", "ename": "Bob"},
        },
    }
    right = {
        "department": {
            # right renames D1 -> B (consistent with D2=A)
            "D1": {"dcode": "B", "dname": "Engineering"},
            "D2": {"dcode": "A", "dname": "Sales"},
        },
        "employee": {
            # right repoints E1 -> B (FK to D1, composite (B,T) distinct)
            "E1": {"eno": "E1", "dcode": "B", "tag": "T", "ename": "Alice"},
            "E2": {"eno": "E2", "dcode": "A", "tag": "T", "ename": "Bob"},
        },
    }
    return baseline, left, right


def unsat_snapshots() -> tuple[Schema, dict, dict, dict]:
    schema = Schema((
        TableSchema(
            name="dept",
            columns=(ColumnSpec("dcode", nullable=False),
                     ColumnSpec("dname", nullable=True)),
            business_key=("dcode",),
        ),
        TableSchema(
            name="emp",
            columns=(ColumnSpec("eno", nullable=False),
                     ColumnSpec("dcode", nullable=False),
                     ColumnSpec("ename", nullable=False)),
            business_key=("eno",),
            foreign_keys=(ForeignKey(("dcode",), "dept", ("dcode",)),),
        ),
    ))
    baseline = {
        "dept": {
            "d1": {"dcode": "D1", "dname": "Engineering"},
            "d2": {"dcode": "D2", "dname": "Sales"},
        },
        "emp": {
            "e1": {"eno": "E1", "dcode": "D1", "ename": "Alice"},
        },
    }
    # Left-only change: repoint e1 to a business key that no department has.
    left = {
        "dept": dict(baseline["dept"]),
        "emp": {
            "e1": {"eno": "E1", "dcode": "D9", "ename": "Alice"},
        },
    }
    right = baseline
    return schema, baseline, left, right  # type: ignore[return-value]


def main() -> None:
    print("#" * 72)
    print("# Scenario 1: two conflicts x two options, only one of four is valid")
    print("#" * 72)
    schema = canonical_schema()
    base, left, right = canonical_snapshots()
    report = merge_branches(schema, base, left, right)
    print(render_report(report))

    assert report.feasible, "canonical scenario should have exactly one feasible combo"
    assert report.feasible_count == 1, report.feasible_count
    viable = report.viable_values()
    cids = [c.id for c in report.conflicts]
    assert len(cids) == 2
    assert viable[cids[0]] == ["B"], viable
    assert viable[cids[1]] == ["B"], viable
    chosen = report.combinations[0]
    assert chosen.assignment == {cids[0]: "right", cids[1]: "right"}
    print("\n[demo] canonical assertions passed: unique feasible combo is "
          "both-right (B, B); each conflict's only extendable value is B.\n")

    print("#" * 72)
    print("# Scenario 2: no feasible combination -> retain baseline + unsat core")
    print("#" * 72)
    schema2, base2, left2, right2 = unsat_snapshots()
    report2 = merge_branches(schema2, base2, left2, right2)
    print(render_report(report2))
    assert not report2.feasible
    assert report2.unsat_core is not None
    core_ids = [c.constraint_id for c in report2.unsat_core.constraint_items]
    assert any(cid.startswith("fk:emp(dcode)") for cid in core_ids), core_ids
    retained = report2.retained_snapshot()
    assert retained.tables["emp"]["e1"]["dcode"] == "D1"
    print("\n[demo] unsat assertions passed: FK core located, baseline retained.\n")


if __name__ == "__main__":
    main()
