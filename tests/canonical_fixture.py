"""Shared synthetic fixtures for mergekit tests.

The headline fixture is the task's required interleaving check: two local
column conflicts, each with exactly two options, four combinations total,
and exactly one combination satisfying every constraint (implicit business
key uniqueness, an explicit composite unique key, a business-key foreign
key and NOT NULL declarations).
"""

from __future__ import annotations

import copy

from mergekit import ColumnSpec, ForeignKey, Schema, TableSchema

C_DEPT_CODE = "department.D1.dcode"
C_EMP_DCODE = "employee.E1.dcode"

CANONICAL_BOTH_RIGHT = {C_DEPT_CODE: "right", C_EMP_DCODE: "right"}
CANONICAL_BOTH_LEFT = {C_DEPT_CODE: "left", C_EMP_DCODE: "left"}
CANONICAL_LEFT_RIGHT = {C_DEPT_CODE: "left", C_EMP_DCODE: "right"}
CANONICAL_RIGHT_LEFT = {C_DEPT_CODE: "right", C_EMP_DCODE: "left"}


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
                ForeignKey(columns=("dcode",), ref_table="department",
                           ref_columns=("dcode",)),
            ),
        ),
    ))


def _canonical_raw() -> tuple[dict, dict, dict]:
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
            # Both sides rename D1 from D0; left chooses A which collides
            # with the unchanged D2 business key A.
            "D1": {"dcode": "A", "dname": "Engineering"},
            "D2": {"dcode": "A", "dname": "Sales"},
        },
        "employee": {
            # Left repoints E1 to A: duplicates E2's composite (A, T).
            "E1": {"eno": "E1", "dcode": "A", "tag": "T", "ename": "Alice"},
            "E2": {"eno": "E2", "dcode": "A", "tag": "T", "ename": "Bob"},
        },
    }
    right = {
        "department": {
            # Right chooses B: unique against {A} and keeps the FK target.
            "D1": {"dcode": "B", "dname": "Engineering"},
            "D2": {"dcode": "A", "dname": "Sales"},
        },
        "employee": {
            # Right repoints E1 to B: FK target D1=B exists and the
            # composite (B, T) differs from E2's (A, T).
            "E1": {"eno": "E1", "dcode": "B", "tag": "T", "ename": "Alice"},
            "E2": {"eno": "E2", "dcode": "A", "tag": "T", "ename": "Bob"},
        },
    }
    return baseline, left, right


def canonical_snapshots() -> tuple[dict, dict, dict]:
    base, left, right = _canonical_raw()
    return copy.deepcopy(base), copy.deepcopy(left), copy.deepcopy(right)


def badge_unsat_fixture() -> tuple[Schema, dict, dict, dict]:
    """Canonical coupling plus a fixed left-only NOT NULL violation.

    A ``badge`` NOT NULL column is added to employee; the left branch alone
    sets E2.badge to NULL.  That auto-carried fixed fact makes every one of
    the four combinations infeasible, so the minimal core must surface the
    NOT NULL declaration (the coupling constraints alone still admit the
    both-right combo).
    """
    schema = Schema((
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
                ColumnSpec("badge", nullable=False),
            ),
            business_key=("eno",),
            unique_keys=(("dcode", "tag"),),
            foreign_keys=(
                ForeignKey(columns=("dcode",), ref_table="department",
                           ref_columns=("dcode",)),
            ),
        ),
    ))
    base, left, right = canonical_snapshots()
    for snapshot in (base, left, right):
        for rid, row in snapshot["employee"].items():
            row["badge"] = f"B-{rid}"
    left["employee"]["E2"]["badge"] = None  # single-side auto change -> fixed
    return schema, base, left, right


def fk_break_fixture() -> tuple[Schema, dict, dict, dict]:
    """One left-only change repoints a child to a missing parent business key."""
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
    left = {
        "dept": copy.deepcopy(baseline["dept"]),
        "emp": {
            "e1": {"eno": "E1", "dcode": "D9", "ename": "Alice"},
        },
    }
    right = copy.deepcopy(baseline)
    return schema, baseline, left, right


def two_defect_fixture() -> tuple[Schema, dict, dict, dict]:
    """Two independent fixed defects from one-sided auto-carried changes."""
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
            "e2": {"eno": "E2", "dcode": "D2", "ename": "Bob"},
        },
    }
    left = copy.deepcopy(baseline)
    # Defect 1: dangling foreign key on e1.
    left["emp"]["e1"]["dcode"] = "D9"
    # Defect 2: business-key duplicate (e2.eno becomes e1's E1).
    left["emp"]["e2"]["eno"] = "E1"
    right = copy.deepcopy(baseline)
    return schema, baseline, left, right
