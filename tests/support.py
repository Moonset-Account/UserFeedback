"""Shared fixtures for the statement-audit tests."""

from __future__ import annotations

import unittest

import stmt_audit as sa


def make_schema(*, child_unique=None, parent_unique=None):
    parent = sa.Table(
        "parent",
        columns=("id", "name"),
        key_columns=("id",),
        unique_columns=parent_unique or (),
    )
    child = sa.Table.child_of(
        parent,
        name="child",
        columns=("id", "parent_id", "note"),
        key_columns=("id",),
        fk_columns=("parent_id",),
    )
    if child_unique:
        child = sa.Table(
            name="child",
            columns=("id", "parent_id", "note"),
            key_columns=("id",),
            unique_columns=child_unique,
            foreign_key=sa.ForeignKey(("parent_id",), ("id",)),
            parent=parent,
        )
    return parent, child


def initial_rows():
    return {
        "parent": {
            1: {"id": "P1", "name": "one"},
            2: {"id": "P2", "name": "two"},
            3: {"id": "P3", "name": "three"},
        },
        "child": {
            10: {"id": "C1", "parent_id": "P1", "note": "alpha"},
            11: {"id": "C2", "parent_id": "P1", "note": "beta"},
            12: {"id": "C3", "parent_id": "P3", "note": "gamma"},
        },
    }


class FixtureTestCase(unittest.TestCase):
    child_unique = None
    parent_unique = None

    def make_db(self, rows=None):
        parent, child = make_schema(
            child_unique=self.child_unique, parent_unique=self.parent_unique
        )
        self.parent, self.child = parent, child
        return sa.Database(parent, child, rows=dict(initial_rows()) if rows is None else rows)

    def assert_state(self, db, table, expected):
        rows = {rid: image.to_dict() for rid, image in db.rows(table).items()}
        self.assertEqual(rows, expected)
