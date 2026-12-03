"""Public API for the grouped cursor.

Typical use::

    store = TableStore()
    ... insert rows ...
    snap = store.snapshot()
    cursor = GroupCursor(store, snap, Filters(a=Predicate("score>=2", ...)))
    group = cursor.next_group()          # qualifies, children not expanded
    for subgroup in group.subgroups():   # lazy, one table only
        ...
    bm = group.bookmark()                # bound to snap + filters
    resumed = restore(store, bm)         # same snapshot, same position

See ``README.md`` for the full contract.
"""

from .cursor import (
    Bookmark,
    ChildStream,
    Filters,
    Group,
    GroupCursor,
    Predicate,
    Resume,
    restore,
)
from .errors import BookmarkError, CursorError, FilterMismatch, SnapshotError
from .model import GroupA, GroupB, MasterRow
from .store import CountedDelayedReader, ReaderStats, Snapshot, TableStore

__all__ = [
    "Bookmark",
    "BookmarkError",
    "ChildStream",
    "CountedDelayedReader",
    "CursorError",
    "FilterMismatch",
    "Filters",
    "Group",
    "GroupA",
    "GroupB",
    "GroupCursor",
    "MasterRow",
    "Predicate",
    "ReaderStats",
    "Resume",
    "Snapshot",
    "SnapshotError",
    "TableStore",
    "restore",
]
