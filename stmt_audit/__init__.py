"""Statement-level transition-table auditing for a parent/child database.

Quick start::

    parent = Table("parent", columns=("id", "name"), key_columns=("id",))
    child = Table.child_of(
        parent, name="child", columns=("id", "parent_id", "note"),
        key_columns=("id",), fk_columns=("parent_id",),
    )
    db = Database(parent, child, rows={
        "parent": {1: {"id": "P1", "name": "one"}, 2: {"id": "P2", "name": "two"}},
        "child": {10: {"id": "C1", "parent_id": "P1", "note": "n"}},
    })
    result = db.execute([
        Update(parent, 1, {"id": "P2"}),
        Update(parent, 2, {"id": "P1"}),
    ])
"""

from .executor import Database
from .model import (
    ConstraintViolation,
    Delete,
    ForeignKey,
    RowChange,
    RowImage,
    StatementResult,
    StateSnapshot,
    Table,
    TableConfigError,
    TableTransition,
    Update,
)

__version__ = "0.1.0"

__all__ = [
    "ConstraintViolation",
    "Database",
    "Delete",
    "ForeignKey",
    "RowChange",
    "RowImage",
    "StatementResult",
    "StateSnapshot",
    "Table",
    "TableConfigError",
    "TableTransition",
    "Update",
    "__version__",
]
