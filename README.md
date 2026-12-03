# Grouped cursor over one master table and two child tables

A small, dependency-free Python 3.11 library that streams a master table to a
client which expands it level by level (master → subgroup table A → item table
B).  The client may bookmark at any level, skip a whole group, or go back up
one level, and a bookmark's continuation point is pinned to the three-table
snapshot and filter set that existed when it was taken.

## Requirements

* Python 3.11.6 (standard library only; no third-party packages)

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

All tests use local, synthetic in-memory data; nothing is fetched from the
network and no credentials are read.

## Public API

Import from the package root:

```python
from group_cursor import (
    MasterRow, GroupA, GroupB,          # row models
    TableStore, Snapshot, CountedDelayedReader, ReaderStats,
    Filters, Predicate, GroupCursor, Group,
    Bookmark, Resume, restore,
    CursorError, BookmarkError, SnapshotError, FilterMismatch,
)
```

### Rows

| Type       | Fields                                              | Notes                                  |
|------------|-----------------------------------------------------|----------------------------------------|
| `MasterRow`| `pk, key, a, b, payload`                            | `pk` is the physical row identity      |
| `GroupA`   | `master_pk, pk, owner, score, payload`              | subgroup table (one-to-many on master) |
| `GroupB`   | `master_pk, pk, label, rank, payload`               | item table (one-to-many on master)     |

`key` is the business key and **may repeat**: two master rows with the same
`key` are two distinct groups.

### `TableStore(delay=0.0)`

In-memory three-table store.

* `insert_master / insert_group_a / insert_group_b(row)` – insert (duplicate
  physical `pk` in the same table raises `ValueError`).
* `delete_master / delete_group_a / delete_group_b(pk)` – delete by physical row.
* `snapshot() -> Snapshot` – bumps the version and freezes all three tables
  together.  Deleting or inserting afterwards does not affect old snapshots.
* `master_reader(snap, start=0)`, `group_a_reader(snap, master_pk, after_pk=None)`,
  `group_b_reader(snap, master_pk, after_pk=None)` – counted, delayed readers.
* `stats: ReaderStats`, `delay: float` – shared counters and per-row sleep.

### `CountedDelayedReader` / `ReaderStats`

Each reader sleeps `delay` seconds **per row actually pulled** and increments
`stats.master_rows`, `stats.a_rows` or `stats.b_rows` (with per-master
counters and a `trace` list).  A reader that is never pulled costs zero rows
and zero time; `pull()` returns `None` at exhaustion.

### `Predicate(name, fn)` and `Filters(a=None, b=None)`

* A child table with a predicate is **required**: a master qualifies only if
  at least one of its rows in that table satisfies the predicate.
* A child table with `None` is **optional**: a missing or entirely filtered-out
  child table yields an empty group rather than suppressing the master.
* `Predicate.name` is the filter's identity in bookmarks; resuming with a
  differently-named filter set raises `FilterMismatch`.

### `GroupCursor(store, snapshot, filters=None)`

Master-level, forward-only stream.

* `next_group() -> Group | None` – next qualifying master.  Qualification
  probes the *required* child tables one at a time and stops each probe at the
  first matching row, so a master with N rows in A and M rows in B costs at
  most N+M pulls, never N×M.  Children are not expanded here.
* `skip_group() -> bool` / `skip_groups(count) -> int` – advance past whole
  groups without expanding them.
* `group_at(master_pk) -> Group` – re-open a physical master row (also the
  "go back up" step).  Raises `BookmarkError` if the row is absent from the
  snapshot.
* `bookmark() -> Bookmark` – root-level bookmark.
* `position` / `remaining_candidates` / `close()`.

### `Group` (an expanded master row)

* `subgroups(after_pk=None) -> ChildStream` – visible table-A rows.
* `items(after_pk=None) -> ChildStream` – visible table-B rows.
* `visible(table, after_pk=None) -> ChildStream` – `table` is `"a"` or `"b"`.
* `bookmark(table=None, child_pk=None)` – group-level bookmark, or a
  child-level one when `table` is given.
* `up() -> GroupCursor` – back to the master level, continuing after this group.
* `master`, `master_pk`, `key_value`.

The two child streams are **independent and lazy**.  Nothing zips, multiplies
or pre-joins them; draining all of A performs zero pulls from B.

### `ChildStream`

* Iterable / iterator; `next()` / `skip(count)`.
* `bookmark()` – child-level bookmark positioned after the last consumed row.
* `parent() -> Group` – back up one level; child streams restart from the start.
* `last_child_pk`, `consumed`, `exhausted`, `table`.

### `Bookmark`

A frozen dataclass holding:

* `snapshot` – the frozen three-table snapshot (and its `version`);
* `filters` – the filter binding (exposed as `filters_key`);
* `level` – `"root"`, `"group"`, `"a"` or `"b"`;
* `master_index` – the physical master position to resume at;
* `master_pk`, `child_after_pk` – physical row anchors for deeper levels.

### `restore(store, bookmark, filters=None) -> Resume`

Rebuilds a cursor against the exact snapshot the bookmark was bound to.

* `Resume.cursor` – positioned for master-level continuation.
* `Resume.group` – present for `group`/`a`/`b` bookmarks.
* `Resume.child_stream()` – continues the exact child stream of an `a`/`b`
  bookmark, starting *after* `child_after_pk` (earlier rows are not re-read).

`restore` raises:

| Exception        | When                                                              |
|------------------|-------------------------------------------------------------------|
| `BookmarkError`  | malformed/tampered bookmark, unknown level, out-of-range index,   |
|                  | master/child row absent from the snapshot                        |
| `SnapshotError`  | the snapshot does not belong to this store                         |
| `FilterMismatch` | resume filters differ from the bookmark's binding                 |

## Contract highlights

* **Snapshot isolation.**  A bookmark captures all three tables at creation.
  Later inserts, deletes and new snapshots cannot move its continuation point
  or change which children it sees.
* **Same key, different physical rows.**  Grouping is by physical `pk`, never
  by business `key`; duplicates are all delivered.
* **Optional child tables.**  A master whose optional child table is missing
  or fully filtered is still delivered, with an empty child stream.
* **Any-level bookmarks.**  Root, group and child bookmarks all restore; a
  child bookmark can resume at the child or at its parent group.
* **Skip without cross-join.**  Skipping a master with large A and B tables
  costs at most `len(A) + len(B)` pulls and leaves the other side untouched
  when the first required side already fails.
* **Linear, lazy reads.**  All three levels are served by counted, per-row
  delayed readers; per-row delay makes skipped work observable as saved time.

## Verification scope (what the tests actually exercise)

`tests/test_grouping.py`
* both filters required → only masters visible on both sides;
* A-only / B-only filters, optional side included with empty group;
* duplicate business keys kept as separate physical groups;
* empty master table, masters with no children;
* level navigation: `skip_group(s)`, `group_at`, `up`, `parent`, invalid table.

`tests/test_bookmarks.py`
* root/group/child bookmarks, resume positions, filter binding, foreign
  snapshot rejection;
* inserts and deletes after a bookmark do not change the resumed view;
  out-of-range/tampered/missing-row bookmarks rejected;
* child bookmark resumes after the last row without re-reading earlier rows.

`tests/test_laziness.py`
* qualification short-circuits after the first match per table;
* skipping a master with 50 A and 40 B rows costs ≤ 90 pulls, never 2000,
  and does not touch B when A fails first;
* expanding one side does not pull from the other; draining A makes zero B
  pulls;
* per-row delay scales with rows read, untouched cursors cost nothing;
* reader counters (`pull`, exhaustion, `start` offset) are exact.

`tests/test_interleaving.py`
* two cursors on one snapshot advance independently;
* master and child levels interleaved, half-consumed streams, bookmark
  mid-stream while continuing the other side;
* linear pull count under interleaved expansion (88 pulls vs 800 for a
  Cartesian product);
* bookmarks at start/end of stream, deleted master, immutable snapshot data,
  closed cursor.

Boundaries not exercised: concurrent threads/processes (the store is
single-threaded, in-memory), or any database/network backend.
