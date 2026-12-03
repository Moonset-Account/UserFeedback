"""Versioned snapshots and counted, delayed row readers.

The store is deliberately simple: three in-memory tables.  Every snapshot is
an immutable copy of the three tables at one point in time, so later inserts
and deletes cannot disturb a cursor or a bookmark created against an older
snapshot.

Each level has its own counted reader: the master stream, the table-A reader
and the table-B reader.  A reader sleeps once per pulled row, which makes
laziness observable in wall-clock time as well as in the counters.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Optional

from .errors import SnapshotError
from .model import GroupA, GroupB, MasterRow


@dataclass
class ReaderStats:
    """Counts rows actually pulled through the counted readers."""

    master_rows: int = 0
    a_rows: int = 0
    b_rows: int = 0
    per_master_a: Counter = field(default_factory=Counter)
    per_master_b: Counter = field(default_factory=Counter)
    trace: list = field(default_factory=list)

    def record(self, level: str, master_pk: Optional[int]) -> None:
        if level == "master":
            self.master_rows += 1
        elif level == "a":
            self.a_rows += 1
            if master_pk is not None:
                self.per_master_a[master_pk] += 1
        elif level == "b":
            self.b_rows += 1
            if master_pk is not None:
                self.per_master_b[master_pk] += 1
        else:  # pragma: no cover - defensive
            raise ValueError(f"unknown reader level: {level!r}")
        self.trace.append((level, master_pk))

    def reset(self) -> None:
        self.master_rows = 0
        self.a_rows = 0
        self.b_rows = 0
        self.per_master_a.clear()
        self.per_master_b.clear()
        self.trace.clear()

    @property
    def child_rows(self) -> int:
        return self.a_rows + self.b_rows


class CountedDelayedReader:
    """Wrap a row source, sleeping and counting once per pulled row.

    ``pull`` is the only entry point that advances the source.  A reader that
    is never pulled never touches its table, so skipping a subtree costs zero
    counted rows and zero time.
    """

    def __init__(
        self,
        level: str,
        rows: Iterable[Any],
        stats: ReaderStats,
        master_pk: Optional[int] = None,
        delay: float = 0.0,
    ) -> None:
        self.level = level
        self._iter: Iterator[Any] = iter(rows)
        self._stats = stats
        self._master_pk = master_pk
        self._delay = delay
        self.pulled = 0

    def pull(self) -> Optional[Any]:
        """Return the next row, or ``None`` when the source is exhausted."""

        try:
            row = next(self._iter)
        except StopIteration:
            return None
        if self._delay:
            time.sleep(self._delay)
        self._stats.record(self.level, self._master_pk)
        self.pulled += 1
        return row

    def __iter__(self) -> "CountedDelayedReader":
        return self

    def __next__(self) -> Any:
        row = self.pull()
        if row is None:
            raise StopIteration
        return row


@dataclass(frozen=True)
class Snapshot:
    """An immutable, consistently-versioned view of all three tables.

    ``origin`` is an opaque store token, compared by identity, so a snapshot
    (or a bookmark carrying one) can only be used with the exact store that
    produced it.  The version is also carried so diagnostics and bookmarks can
    speak about it.
    """

    version: int
    masters: tuple
    groups_a: tuple
    groups_b: tuple
    origin: object = field(default=None, compare=False, repr=False)

    def rows_a_for(self, master_pk: int) -> list:
        return [g for g in self.groups_a if g.master_pk == master_pk]

    def rows_b_for(self, master_pk: int) -> list:
        return [g for g in self.groups_b if g.master_pk == master_pk]


class TableStore:
    """Three in-memory tables with immutable, versioned snapshots."""

    def __init__(self, delay: float = 0.0) -> None:
        self._masters: list = []
        self._groups_a: list = []
        self._groups_b: list = []
        self._version = 0
        self._origin = object()
        self._latest: Optional[Snapshot] = None
        self.delay = delay
        self.stats = ReaderStats()

    # -- mutation ---------------------------------------------------------

    def insert_master(self, row: MasterRow) -> None:
        self._assert_unique_pk(self._masters, row.pk, "master")
        self._masters.append(row)

    def insert_group_a(self, row: GroupA) -> None:
        self._assert_unique_pk(self._groups_a, row.pk, "group A")
        self._groups_a.append(row)

    def insert_group_b(self, row: GroupB) -> None:
        self._assert_unique_pk(self._groups_b, row.pk, "group B")
        self._groups_b.append(row)

    def delete_master(self, pk: int) -> None:
        self._masters = [m for m in self._masters if m.pk != pk]

    def delete_group_a(self, pk: int) -> None:
        self._groups_a = [g for g in self._groups_a if g.pk != pk]

    def delete_group_b(self, pk: int) -> None:
        self._groups_b = [g for g in self._groups_b if g.pk != pk]

    @staticmethod
    def _assert_unique_pk(rows: list, pk: int, label: str) -> None:
        if any(r.pk == pk for r in rows):
            raise ValueError(f"duplicate {label} physical row pk {pk}")

    # -- snapshots --------------------------------------------------------

    def snapshot(self) -> Snapshot:
        """Bump the version and freeze all three tables together."""

        self._version += 1
        snap = Snapshot(
            version=self._version,
            masters=tuple(self._masters),
            groups_a=tuple(self._groups_a),
            groups_b=tuple(self._groups_b),
            origin=self._origin,
        )
        self._latest = snap
        return snap

    def current_snapshot(self) -> Snapshot:
        """Snapshot of the latest frozen state, creating one if needed."""

        if self._latest is None:
            return self.snapshot()
        return self._latest

    def _require_snapshot(self, snap: Snapshot) -> None:
        if not isinstance(snap, Snapshot) or getattr(snap, "origin", None) is not self._origin:
            raise SnapshotError(
                f"snapshot version {getattr(snap, 'version', None)!r} is not available "
                "from this store"
            )

    # -- counted delayed readers -----------------------------------------

    def master_reader(self, snap: Snapshot, start: int = 0) -> CountedDelayedReader:
        """Counted master-level reader starting at physical index ``start``."""

        if start < 0 or start > len(snap.masters):
            raise ValueError(f"master start index {start} out of range")
        return CountedDelayedReader(
            "master", snap.masters[start:], self.stats, delay=self.delay
        )

    def group_a_reader(
        self, snap: Snapshot, master_pk: int, after_pk: Optional[int] = None
    ) -> CountedDelayedReader:
        rows = _tail_after(snap.rows_a_for(master_pk), after_pk, "a", master_pk)
        return CountedDelayedReader(
            "a", rows, self.stats, master_pk=master_pk, delay=self.delay
        )

    def group_b_reader(
        self, snap: Snapshot, master_pk: int, after_pk: Optional[int] = None
    ) -> CountedDelayedReader:
        rows = _tail_after(snap.rows_b_for(master_pk), after_pk, "b", master_pk)
        return CountedDelayedReader(
            "b", rows, self.stats, master_pk=master_pk, delay=self.delay
        )


def _tail_after(rows: list, after_pk: Optional[int], table: str, master_pk: int) -> list:
    """Return the suffix strictly after ``after_pk``; raise if it is absent."""

    if after_pk is None:
        return rows
    for pos, row in enumerate(rows):
        if row.pk == after_pk:
            return rows[pos + 1 :]
    raise SnapshotError(
        f"child row {after_pk} of table {table} is not under master {master_pk}"
    )
