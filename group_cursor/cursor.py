"""Grouped cursor over one master table and two independent child tables.

Navigation model
----------------
The master table is a flat stream of *groups*.  A group is one physical
master row: two masters sharing a business key are still two groups.  The
group's two child tables are never joined.  Qualification probes table A and
table B separately and stops each probe at its first matching row, so testing
or skipping a master with N table-A rows and M table-B rows costs at most N+M
counted pulls, never N*M.

Expanding a group hands out two independent, lazy, filtered streams:
``Group.subgroups()`` for table A and ``Group.items()`` for table B.  There is
deliberately no combined stream, so the Cartesian product of the two child
tables cannot be materialised by this API.

Bookmarks
---------
A bookmark stores the frozen snapshot it was created against (all three
tables), the filters it was created with, and a physical position: the next
master index plus, for child-level bookmarks, the last consumed child physical
row.  Resuming replays that snapshot, so later inserts and deletes cannot move
the continuation point.  A child-level bookmark can be resumed at the child
(``Resume.child_stream``) or back at its parent group (``Resume.group``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

from .errors import BookmarkError, CursorError, FilterMismatch
from .store import Snapshot, TableStore


@dataclass(frozen=True)
class Predicate:
    """A named, reusable child-row predicate.

    The name is part of a bookmark's binding: two different predicates can
    never be silently substituted for each other.
    """

    name: str
    fn: Callable[[Any], bool]

    def __call__(self, row: Any) -> bool:
        return bool(self.fn(row))


@dataclass(frozen=True)
class Filters:
    """Per-child-table filters.

    A table whose predicate is ``None`` is *optional*: a master with no visible
    rows there still qualifies and is delivered as a group with an empty child
    stream.  A table with a predicate is *required*: the master qualifies only
    if at least one of its rows in that table passes the predicate.
    """

    a: Optional[Predicate] = None
    b: Optional[Predicate] = None

    @property
    def key(self) -> tuple:
        return (self.a.name if self.a else None, self.b.name if self.b else None)

    def predicate_for(self, table: str) -> Optional[Predicate]:
        return self.a if table == "a" else self.b


@dataclass(frozen=True)
class Bookmark:
    """Immutable continuation point bound to one snapshot and one filter set."""

    snapshot: Snapshot
    filters: Filters
    level: str  # "root", "group", "a", "b"
    master_index: int
    master_pk: Optional[int] = None
    child_after_pk: Optional[int] = None

    @property
    def filters_key(self) -> tuple:
        return self.filters.key

    @property
    def snapshot_version(self) -> int:
        return self.snapshot.version


class GroupCursor:
    """Forward-only, resumable stream of qualifying master rows."""

    def __init__(
        self,
        store: TableStore,
        snapshot: Snapshot,
        filters: Optional[Filters] = None,
    ) -> None:
        store._require_snapshot(snapshot)  # package-internal contract
        self._store = store
        self._snapshot = snapshot
        self._filters = filters or Filters()
        self._masters: tuple = snapshot.masters
        self._index = 0
        self._reader = store.master_reader(snapshot, start=0)
        self._closed = False

    # -- metadata ---------------------------------------------------------

    @property
    def snapshot(self) -> Snapshot:
        return self._snapshot

    @property
    def filters(self) -> Filters:
        return self._filters

    @property
    def position(self) -> int:
        """Physical index of the next master candidate to be examined."""

        return self._index

    @property
    def remaining_candidates(self) -> int:
        return len(self._masters) - self._index

    def _seek(self, index: int) -> None:
        """Move the continuation point, recreating the counted master reader."""

        if not 0 <= index <= len(self._masters):
            raise BookmarkError(f"master index {index} is out of range")
        self._index = index
        self._reader = self._store.master_reader(self._snapshot, start=index)

    # -- navigation -------------------------------------------------------

    def next_group(self) -> Optional["Group"]:
        """Return the next qualifying group, or ``None`` at end of snapshot.

        Qualification reads only as much of each required child table as is
        needed to find one visible row; nothing is expanded here.
        """

        self._ensure_open()
        master = self._reader.pull()
        while master is not None:
            self._index += 1
            if self._qualifies(master):
                return Group(self, master, self._index)
            master = self._reader.pull()
        return None

    def skip_group(self) -> bool:
        """Skip one qualifying group without expanding it; report whether one existed."""

        return self.next_group() is not None

    def skip_groups(self, count: int) -> int:
        """Skip up to ``count`` qualifying groups; return the number skipped."""

        if count < 0:
            raise ValueError("count must be non-negative")
        skipped = 0
        while skipped < count:
            if self.next_group() is None:
                break
            skipped += 1
        return skipped

    def group_at(self, master_pk: int) -> "Group":
        """Re-open a group by physical master row, from its first child.

        The cursor's own continuation position is not changed, so this is also
        the step "back up" from a child level to the group level.
        """

        self._ensure_open()
        for pos, master in enumerate(self._masters):
            if master.pk == master_pk:
                return Group(self, master, pos + 1)
        raise BookmarkError(
            f"master physical row {master_pk} is not in snapshot {self._snapshot.version}"
        )

    def bookmark(self) -> Bookmark:
        """Root-level bookmark: resume continues with the next candidate."""

        self._ensure_open()
        return Bookmark(
            snapshot=self._snapshot,
            filters=self._filters,
            level="root",
            master_index=self._index,
        )

    def close(self) -> None:
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise CursorError("cursor is closed")

    # -- qualification ----------------------------------------------------

    def _qualifies(self, master) -> bool:
        if self._filters.a is not None and not self._probe("a", master, self._filters.a):
            return False
        if self._filters.b is not None and not self._probe("b", master, self._filters.b):
            return False
        return True

    def _probe(self, table: str, master, predicate: Predicate) -> bool:
        # Sequential short-circuit: one table at a time, first match stops it.
        reader = self._child_reader(table, master.pk)
        for row in reader:
            if predicate(row):
                return True
        return False

    def _child_reader(self, table: str, master_pk: int, after_pk: Optional[int] = None):
        if table == "a":
            return self._store.group_a_reader(self._snapshot, master_pk, after_pk=after_pk)
        if table == "b":
            return self._store.group_b_reader(self._snapshot, master_pk, after_pk=after_pk)
        raise ValueError(f"unknown child table {table!r}")


class Group:
    """One expanded master row plus lazy access to its visible children."""

    def __init__(self, cursor: GroupCursor, master, next_master_index: int) -> None:
        self._cursor = cursor
        self._master = master
        self._next_master_index = next_master_index

    @property
    def master(self):
        return self._master

    @property
    def master_pk(self) -> int:
        return self._master.pk

    @property
    def key_value(self) -> str:
        return self._master.key

    def subgroups(self, after_pk: Optional[int] = None) -> "ChildStream":
        """Visible table-A children (subgroups), read lazily."""

        return ChildStream(self, "a", after_pk=after_pk)

    def items(self, after_pk: Optional[int] = None) -> "ChildStream":
        """Visible table-B children (items), read lazily."""

        return ChildStream(self, "b", after_pk=after_pk)

    def visible(self, table: str, after_pk: Optional[int] = None) -> "ChildStream":
        if table not in ("a", "b"):
            raise ValueError(f"unknown child table {table!r}")
        return ChildStream(self, table, after_pk=after_pk)

    def bookmark(self, table: Optional[str] = None, child_pk: Optional[int] = None) -> Bookmark:
        """Group-level bookmark, or a child-level one when ``table`` is given."""

        cursor = self._cursor
        cursor._ensure_open()
        if table is None:
            if child_pk is not None:
                raise BookmarkError("child_pk requires a child table")
            level = "group"
            master_pk: Optional[int] = self.master_pk
            after = None
        else:
            if table not in ("a", "b"):
                raise ValueError(f"unknown child table {table!r}")
            level = table
            master_pk = self.master_pk
            after = child_pk
        return Bookmark(
            snapshot=cursor.snapshot,
            filters=cursor.filters,
            level=level,
            master_index=self._next_master_index,
            master_pk=master_pk,
            child_after_pk=after,
        )

    def up(self) -> GroupCursor:
        """Return to the master level; continuation resumes after this group."""

        return self._cursor

    def _visible_rows(self, table: str, after_pk: Optional[int]) -> Iterator[Any]:
        cursor = self._cursor
        cursor._ensure_open()
        predicate = cursor.filters.predicate_for(table)
        reader = cursor._child_reader(table, self.master_pk, after_pk=after_pk)
        for row in reader:
            if predicate is None or predicate(row):
                yield row


class ChildStream:
    """Lazy cursor over one child table of one group.

    Independent per stream: table A and table B are advanced separately.  The
    stream records the last child physical row it yielded so ``bookmark()``
    can be taken at child level.
    """

    def __init__(self, group: Group, table: str, after_pk: Optional[int] = None) -> None:
        if table not in ("a", "b"):
            raise ValueError(f"unknown child table {table!r}")
        self._group = group
        self._table = table
        self._after_pk = after_pk
        self._gen: Optional[Iterator[Any]] = None
        self._last_pk: Optional[int] = None
        self._consumed = 0
        self._exhausted = False

    @property
    def table(self) -> str:
        return self._table

    @property
    def last_child_pk(self) -> Optional[int]:
        return self._last_pk

    @property
    def consumed(self) -> int:
        return self._consumed

    @property
    def exhausted(self) -> bool:
        return self._exhausted

    def _ensure_gen(self) -> Iterator[Any]:
        if self._gen is None:
            self._gen = self._group._visible_rows(self._table, self._after_pk)
        return self._gen

    def __iter__(self) -> "ChildStream":
        return self

    def __next__(self) -> Any:
        try:
            row = next(self._ensure_gen())
        except StopIteration:
            self._exhausted = True
            raise
        self._last_pk = row.pk
        self._consumed += 1
        return row

    def next(self) -> Any:
        return self.__next__()

    def skip(self, count: int = 1) -> int:
        """Advance up to ``count`` visible children; return how many were skipped."""

        if count < 0:
            raise ValueError("count must be non-negative")
        skipped = 0
        while skipped < count:
            try:
                self.__next__()
            except StopIteration:
                break
            skipped += 1
        return skipped

    def bookmark(self) -> Bookmark:
        """Child-level bookmark positioned after the last consumed child."""

        return self._group.bookmark(table=self._table, child_pk=self._last_pk)

    def parent(self) -> Group:
        """Go back up one level to the owning group (children restart at the beginning)."""

        return self._group


@dataclass
class Resume:
    """Result of restoring a bookmark.

    ``cursor`` is positioned for continuation at the master level.  ``group``
    is present for group and child bookmarks.  ``child_stream()`` continues the
    exact child stream a child bookmark was taken from.
    """

    bookmark: Bookmark
    cursor: GroupCursor
    group: Optional[Group] = None

    @property
    def child_table(self) -> Optional[str]:
        return self.bookmark.level if self.bookmark.level in ("a", "b") else None

    def child_stream(self) -> "ChildStream":
        """Continue the child stream named by a child-level bookmark."""

        table = self.child_table
        if table is None or self.group is None:
            raise BookmarkError("bookmark is not at child level")
        return self.group.visible(table, after_pk=self.bookmark.child_after_pk)


def restore(store: TableStore, bookmark: Bookmark, filters: Optional[Filters] = None) -> Resume:
    """Restore ``bookmark`` against the exact snapshot it was bound to.

    Raises ``BookmarkError`` / ``SnapshotError`` / ``FilterMismatch`` when the
    bookmark cannot be honoured.
    """

    if not isinstance(bookmark, Bookmark):
        raise BookmarkError("not a Bookmark")
    store._require_snapshot(bookmark.snapshot)
    bound = bookmark.filters
    if not isinstance(bound, Filters):  # pragma: no cover - defensive
        raise BookmarkError("bookmark has no filter binding")
    if filters is not None and filters.key != bound.key:
        raise FilterMismatch(
            f"bookmark was bound to filters {bound.key}, got {filters.key}"
        )
    if bookmark.level not in ("root", "group", "a", "b"):
        raise BookmarkError(f"unknown bookmark level {bookmark.level!r}")
    masters = bookmark.snapshot.masters
    if not 0 <= bookmark.master_index <= len(masters):
        raise BookmarkError(f"master index {bookmark.master_index} is out of range")

    cursor = GroupCursor(store, bookmark.snapshot, bound)
    cursor._seek(bookmark.master_index)  # deliberate resume position

    if bookmark.level == "root":
        if bookmark.master_pk is not None or bookmark.child_after_pk is not None:
            raise BookmarkError("root-level bookmark must not name a master or child row")
        return Resume(bookmark=bookmark, cursor=cursor)

    if bookmark.master_pk is None:
        raise BookmarkError(f"{bookmark.level}-level bookmark lacks a master physical row")
    group = cursor.group_at(bookmark.master_pk)
    # A tampered master index must agree with the physical row's own position.
    if bookmark.master_index != group._next_master_index:  # noqa: SLF001
        raise BookmarkError(
            f"master index {bookmark.master_index} disagrees with master "
            f"{bookmark.master_pk} at {group._next_master_index - 1}"
        )
    if bookmark.level == "group":
        if bookmark.child_after_pk is not None:
            raise BookmarkError("group-level bookmark must not name a child row")
        return Resume(bookmark=bookmark, cursor=cursor, group=group)

    if bookmark.child_after_pk is not None:
        rows = (
            bookmark.snapshot.rows_a_for(bookmark.master_pk)
            if bookmark.level == "a"
            else bookmark.snapshot.rows_b_for(bookmark.master_pk)
        )
        if not any(row.pk == bookmark.child_after_pk for row in rows):
            raise BookmarkError(
                f"child row {bookmark.child_after_pk} of table {bookmark.level} "
                f"is not under master {bookmark.master_pk}"
            )
    return Resume(bookmark=bookmark, cursor=cursor, group=group)
