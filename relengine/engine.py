"""A tiny relational engine with a snapshot update cursor.

The modelled problem: a batch price update walks a secondary index while it
mutates rows, so updated rows may migrate ahead of or behind the cursor.  A
live cursor would revisit rows (writing twice) or skip them.  ``SnapshotCursor``
freezes, at open time, both the set of qualifying base-table row identities and
their access order.  The batch then plans every target write before touching any
row:

* a target reached through several join rows is written at most once;
* proposals that derive the *same* new value are merged;
* proposals that derive *different* new values withdraw the whole statement and
  the conflicting sources are reported (no row is changed);
* staged state lives in ``relengine.spill`` so a tiny memory budget yields the
  same plan, apply order and affected-row count.

Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Iterable, Iterator, Mapping

from .spill import SpillList, SpillSorter, SpillSpace, StageStats


class EngineError(Exception):
    """Base class for engine-level errors."""


class UnknownTarget(EngineError):
    """A join row referred to a row identity absent from the target table."""


@dataclass(frozen=True)
class Conflict:
    """One distinct new value proposed for a target, with every source."""

    value: Any
    sources: tuple[str, ...]

    @property
    def source(self) -> str:
        """Representative (first-seen) source."""
        return self.sources[0]

    def __str__(self) -> str:
        joined = ", ".join(self.sources)
        return f"{render_value(self.value)} from {joined}"


class UpdateConflict(EngineError):
    """One target was derived two different new values; the batch is withdrawn.

    ``conflicts`` maps target identity to its distinct proposals, ordered by
    first appearance.  Nothing was written when this is raised.
    """

    def __init__(self, conflicts: Mapping[str, "tuple[Conflict, ...]"]) -> None:
        self.conflicts = dict(conflicts)
        pieces = []
        for target, entries in self.conflicts.items():
            rendered = "; ".join(str(entry) for entry in entries)
            pieces.append(f"{target} <- [{rendered}]")
        super().__init__("batch update withdrawn, conflicting values: " + " | ".join(pieces))


@dataclass(frozen=True)
class JoinContribution:
    """One join row's proposed write for ``target``.

    ``source`` is provenance used in conflict reports, e.g. ``"join:r1"``.
    """

    target: str
    value: Any
    source: str


@dataclass(frozen=True)
class UpdateResult:
    """Observable outcome of one successful batch update."""

    updated: tuple[str, ...]  # targets whose stored value changed, in apply order
    affected: int  # len(updated)
    matched: int  # distinct planned targets (merged duplicates counted once)
    access: tuple[str, ...]  # frozen base-row access order
    plan: tuple[tuple[str, Any], ...]  # (target, new value) in apply order
    merged_sources: dict[str, tuple[str, ...]]  # target -> all merged sources
    stats: dict[str, StageStats]

    @property
    def updated_rows(self) -> tuple[str, ...]:
        """Alias kept for readability in reports."""
        return self.updated


def render_value(value: Any) -> str:
    if isinstance(value, Decimal):
        return str(value)
    return repr(value)


def value_key(value: Any) -> tuple[str, Any]:
    """Typed equality key, so ``True`` and ``1`` never merge by accident."""
    if value is None:
        return ("none", None)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("number", Decimal(value))
    if isinstance(value, Decimal):
        return ("number", value)
    if isinstance(value, str):
        return ("string", value)
    raise EngineError(f"unsupported update value of type {type(value)!r}")


def index_sort_key(value: Any) -> tuple[int, Any]:
    """Total order over index keys: numbers, strings, then ``None``."""
    if value is None:
        return (3, "")
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, int):
        return (1, Decimal(value))
    if isinstance(value, Decimal):
        return (1, value)
    if isinstance(value, str):
        return (2, value)
    raise EngineError(f"unsupported index key of type {type(value)!r}")


_MISSING = object()


class Table:
    """Row-identity table with optional secondary indexes.

    Row identities are stable and ordered by insertion.  Writing an indexed
    column moves the row between index buckets but never changes identity order.
    """

    def __init__(self, name: str = "rows", index_columns: Iterable[str] = ()) -> None:
        self.name = name
        self._rows: dict[str, dict[str, Any]] = {}
        self._order: dict[str, int] = {}
        self._indexes: dict[str, dict[Any, list[str]]] = {
            column: {} for column in index_columns
        }
        self._next_order = 0

    # -- data ------------------------------------------------------------
    def insert(self, row_id: str, values: Mapping[str, Any]) -> None:
        if not isinstance(row_id, str) or not row_id:
            raise EngineError("row identity must be a non-empty string")
        if row_id in self._rows:
            raise EngineError(f"duplicate row identity {row_id!r}")
        self._rows[row_id] = dict(values)
        self._order[row_id] = self._next_order
        self._next_order += 1
        for column, buckets in self._indexes.items():
            if column in values:
                buckets.setdefault(values[column], []).append(row_id)

    def row_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._rows, key=self._order.__getitem__))

    def has_row(self, row_id: str) -> bool:
        return row_id in self._rows

    def snapshot(self, row_id: str) -> dict[str, Any]:
        return dict(self._rows[row_id])

    def value(self, row_id: str, column: str) -> Any:
        return self._rows[row_id][column]

    def identity_order(self, row_id: str) -> int:
        return self._order[row_id]

    def values(self) -> dict[str, dict[str, Any]]:
        return {row_id: dict(self._rows[row_id]) for row_id in self.row_ids()}

    # -- index -----------------------------------------------------------
    def iter_index_entries(self, column: str) -> Iterator[tuple[Any, str]]:
        """Stream ``(key, row_id)`` entries in stable scan order.

        Only the current index bucket is materialised, so the scan itself does
        not hold every qualifying identity in memory; ``SnapshotCursor`` stages
        the ones it keeps to disk.
        """
        buckets = self._indexes[column]
        for key in sorted(buckets, key=index_sort_key):
            for row_id in sorted(buckets[key], key=self._order.__getitem__):
                yield key, row_id

    def index_entries(self, column: str) -> tuple[tuple[Any, str], ...]:
        """Snapshot of the whole index in scan order (for reporting)."""
        return tuple(self.iter_index_entries(column))

    def _set_value(self, row_id: str, column: str, value: Any) -> None:
        row = self._rows[row_id]
        old = row.get(column, _MISSING)
        if column in self._indexes and old is not _MISSING:
            bucket = self._indexes[column].get(old)
            if bucket is not None and row_id in bucket:
                bucket.remove(row_id)
                if not bucket:
                    del self._indexes[column][old]
        row[column] = value
        if column in self._indexes:
            self._indexes[column].setdefault(value, []).append(row_id)

    def write_through(self, row_id: str, column: str, value: Any) -> bool:
        """Internal point write; returns whether the stored value changed."""
        if value_key(self.value(row_id, column)) == value_key(value):
            return False
        self._set_value(row_id, column, value)
        return True


# ---------------------------------------------------------------------------
# snapshot cursor


class SnapshotCursor:
    """Base-row identities and access order frozen at ``open()``.

    The frozen identities are staged in a ``SpillList``; iteration never
    re-scans the index, even after updated rows migrate within it.
    """

    def __init__(
        self,
        table: Table,
        column: str,
        predicate: Callable[[Mapping[str, Any]], bool],
        space: SpillSpace,
        budget: int,
    ) -> None:
        if column not in table._indexes:
            raise EngineError(f"no secondary index on column {column!r}")
        self.table = table
        self.column = column
        self.predicate = predicate
        self._space = space
        self._budget = budget
        self._ids: SpillList | None = None

    def open(self) -> "SnapshotCursor":
        if self._ids is not None:
            return self
        staged = SpillList(self._space, self._budget, f"cursor[{self.column}]")
        for _key, row_id in self.table.iter_index_entries(self.column):
            if self.predicate(self.table.snapshot(row_id)):
                staged.append(row_id)
        staged.finish()
        self._ids = staged
        return self

    @property
    def access(self) -> tuple[str, ...]:
        """Frozen access order over base rows (report-sized, built on demand)."""
        self._require_open()
        assert self._ids is not None
        return tuple(self._ids)

    def identities(self) -> Iterator[str]:
        """Frozen qualifying identities, yielded once in access order."""
        self._require_open()
        assert self._ids is not None
        yield from self._ids

    def stats(self) -> StageStats:
        self._require_open()
        assert self._ids is not None
        return self._ids.stats()

    def _require_open(self) -> None:
        if self._ids is None:
            raise EngineError("cursor is not open; call open() first")


# ---------------------------------------------------------------------------
# batch update


def run_batch_update(
    table: Table,
    *,
    index_column: str,
    predicate: Callable[[Mapping[str, Any]], bool],
    new_value: Callable[[Mapping[str, Any]], Any] | None = None,
    join: Callable[[Mapping[str, Any]], Iterable[JoinContribution]] | None = None,
    space: SpillSpace | None = None,
    budget: int = 8,
    name: str = "update-batch",
) -> UpdateResult:
    """Run one batch update against a snapshot cursor.

    Exactly one of ``new_value`` or ``join``:

    * ``new_value(row)`` updates each qualifying cursor row itself, source
      ``"row:<id>"``.
    * ``join(row)`` returns ``JoinContribution`` records; several cursor rows
      may propose writes for the same target.  Equal proposals merge into one
      write, different proposals withdraw the entire statement.

    ``budget`` is the maximum number of records held in memory by each staging
    container; results do not depend on it.
    """
    if (new_value is None) == (join is None):
        raise EngineError("supply exactly one of new_value or join")
    if budget < 2:
        raise EngineError("budget must be at least 2")

    owns_space = space is None
    active = SpillSpace() if space is None else space
    cursor = SnapshotCursor(table, index_column, predicate, active, budget)
    try:
        cursor.open()
        return _plan_and_apply(table, cursor, new_value, join, active, budget)
    finally:
        if owns_space:
            active.close()


def _plan_and_apply(
    table: Table,
    cursor: SnapshotCursor,
    new_value: Callable[[Mapping[str, Any]], Any] | None,
    join: Callable[[Mapping[str, Any]], Iterable[JoinContribution]] | None,
    space: SpillSpace,
    budget: int,
) -> UpdateResult:
    # Pass 1 (streaming): read qualifying rows once, in frozen access order, and
    # stage every proposed write.  ``access_seq`` records where in the frozen
    # order the proposal was read; it decides the apply order later.  Nothing is
    # written yet, so index migration cannot disturb the read.
    stage = SpillSorter(space, budget, "contributions")
    seq = 0
    for access_seq, row_id in enumerate(cursor.identities()):
        row = table.snapshot(row_id)
        if join is None:
            assert new_value is not None
            proposals: Iterable[JoinContribution] = (
                JoinContribution(row_id, new_value(row), f"row:{row_id}"),
            )
        else:
            proposals = join(row)
        for proposal in proposals:
            if not table.has_row(proposal.target):
                raise UnknownTarget(f"unknown target row {proposal.target!r}")
            # Group by target identity order; ties keep read order.
            stage.add((table.identity_order(proposal.target), access_seq, seq), (
                proposal.target,
                value_key(proposal.value),
                proposal.value,
                proposal.source,
                access_seq,
            ))
            seq += 1
    stage.finish()

    # Pass 2 (streaming over the sorted contributions): merge identical
    # derivations per target, detect conflicts, and emit one plan record per target
    # keyed by first touch.  Only the distinct values of the current target are
    # held in memory; the plan itself is staged in another sorter.
    conflicts: dict[str, list[Conflict]] = {}
    plan_sorter = SpillSorter(space, budget, "plan")
    current: str | None = None
    distinct: list[tuple[tuple[str, Any], Any, list[str]]] = []
    first_touch = 0

    def settle() -> None:
        if current is None:
            return
        if len(distinct) > 1:
            conflicts[current] = [
                Conflict(value, tuple(group)) for _key, value, group in distinct
            ]
        else:
            value = distinct[0][1]
            sources = tuple(distinct[0][2])
            plan_sorter.add(
                (first_touch, table.identity_order(current)),
                (current, value, sources),
            )

    for (_order, access_seq, _seq), (target, key, value, source, _access) in stage:
        if target != current:
            settle()
            current = target
            distinct = []
            first_touch = access_seq
        for existing_key, _value, group in distinct:
            if existing_key == key:
                group.append(source)
                break
        else:
            distinct.append((key, value, [source]))
    settle()
    plan_sorter.finish()

    if conflicts:
        raise UpdateConflict(
            {target: tuple(entries) for target, entries in conflicts.items()}
        )

    # Pass 3: write each target once, in first-touch order, against the frozen
    # snapshot.  The cursor is never re-scanned, so rows that migrate ahead of
    # or behind the cursor are neither revisited nor skipped.
    updated: list[str] = []
    plan: list[tuple[str, Any]] = []
    merged_sources: dict[str, tuple[str, ...]] = {}
    for _key, (target, value, sources) in plan_sorter:
        plan.append((target, value))
        merged_sources[target] = sources
        if table.write_through(target, cursor.column, value):
            updated.append(target)

    return UpdateResult(
        updated=tuple(updated),
        affected=len(updated),
        matched=len(plan),
        access=cursor.access,
        plan=tuple(plan),
        merged_sources=merged_sources,
        stats={
            "cursor": cursor.stats(),
            "contributions": stage.stats(),
            "plan": plan_sorter.stats(),
        },
    )
