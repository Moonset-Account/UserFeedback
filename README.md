# relengine — snapshot update cursor over a secondary index

A small, dependency-free relational engine that answers one question: **how do
you run a batch update through a secondary index when the update itself moves
rows out from under the cursor?**

Rows are stored by a stable *row identity*. A secondary index is
`(key → row identities)` and is re-sorted on every read, so writing an indexed
column changes where the row appears. A live (re-scanning) cursor therefore
visits some rows twice and skips others (this repository demonstrates the
failure, see `tests/test_scenarios.py::LiveCursorContrast`).

`SnapshotCursor` instead freezes at `open()`:

* the **set of qualifying base rows**, evaluated against a snapshot of each row;
* the **access order** of those rows (index order at open time, with
  insertion-order tie-breaking inside a key bucket).

Every batch then runs in three passes, all spill-friendly:

1. read the frozen base rows once in access order and stage each proposed write
   to disk, tagged with the read position;
2. merge proposals per target: identical values collapse into one write,
   different values withdraw the whole statement with a conflict report;
3. apply the frozen plan in first-touch order, one write per target, with no
   re-scan — so index migration cannot cause a second visit or a skip.

Staging uses `relengine.spill`: bounded in-memory buffers plus JSON-lines
segment files in a private temporary directory, so the plan, apply order and
affected-row count are identical at every memory budget.

## Public API

```python
import relengine as R
```

* `R.Table(name="rows", index_columns=())`
  * `.insert(row_id, {column: value})` — identity must be a non-empty `str`
    and unique; insertion order defines identity order.
  * `.snapshot(row_id) -> dict`, `.value(row_id, column)`, `.row_ids()`,
    `.values()`, `.has_row()`, `.identity_order()`
  * `.iter_index_entries(column) -> Iterator[(key, row_id)]` — scan order;
    only one bucket is held in memory at a time.
  * `.index_entries(column) -> tuple[(key, row_id)]` — same, materialised.
  * `.write_through(row_id, column, value) -> bool` — point write, keeps the
    index consistent, returns whether the stored value changed.
* `R.SnapshotCursor(table, column, predicate, space, budget)`
  * `.open()` → self (idempotent), stages the frozen identities in a
    `SpillList`; `.identities()` yields them once in access order;
    `.access` is the frozen access order; `.stats()` returns `StageStats`.
* `R.run_batch_update(table, *, index_column, predicate, new_value=None, join=None, space=None, budget=8, name="update-batch") -> UpdateResult`
  * exactly one of `new_value` / `join`.
  * `new_value(row)` updates each cursor row itself (source `row:<id>`).
  * `join(row)` returns `JoinContribution(target, value, source)` records;
    several cursor rows may target the same row.
  * `budget` is the maximum records held in memory per staging container;
    `space` lets a caller own/observe the spill directory (default: a private
    temp dir removed after the call). `budget < 2` is rejected.
* `R.UpdateResult` — frozen dataclass:
  * `.updated` / `.updated_rows` — target ids written, in apply order;
  * `.affected` — rows whose stored value actually changed;
  * `.matched` — distinct planned targets (merged duplicates counted once);
  * `.plan` — `((target, new_value), ...)` in apply order;
  * `.access` — frozen access order;
  * `.merged_sources` — target → every merged source, in read order;
  * `.stats` — `{"cursor", "contributions", "plan"} → StageStats`.
* `R.UpdateConflict(EngineError)` — `.conflicts` maps target →
  `(Conflict(value, sources), ...)` in first-appearance order; nothing written.
* `R.UnknownTarget(EngineError)` — a join row named a row id outside the table;
  raised before any write.
* `R.SpillSpace(root=None)`, `R.SpillList(space, budget, name)`,
  `R.SpillSorter(space, budget, name)`, `R.StageStats(name, records, segments, peak_in_memory)`.

Supported staged scalars: `None`, `bool`, `int`, `str`, `Decimal`, and
tuples/lists/dicts of these. `float` is rejected so index keys stay exact.

## Semantics

* **Snapshot base set.** A row written *into* the predicate range during the
    batch is never added to the base set (`ReentryTests`); a row written *out*
    of range still receives its planned write.
* **One write per target.** Duplicate join rows for the same target merge when
    their derived values are equal (typed/int–Decimal equality), and only one
    write is issued.
* **Conflicts withdraw the statement.** Different derived values for one target
    raise `UpdateConflict` naming every distinct value with its sources; no row
    is changed, including rows that were not conflicting.
* **Affected ≠ matched.** A planned target whose new value equals the stored
    value is matched but not counted as affected.
* **Apply order.** Plan order is the first time a target was touched in the
    frozen access order, tie-broken by target identity order.

## Observable index migration

Run: `python3 -m unittest discover -s tests -v`

* Key swap `1,2,3 → 4−tier`: access `('a','b','c')`, plan
  `(('a',3),('b',2),('c',1))`, matched 3, affected 2 (b is unchanged), final
  index `((1,'c'),(2,'b'),(3,'a'))`.
* Growing keys migrate ahead of the cursor; shrinking keys migrate behind;
  neither is revisited or skipped (`IndexKeySwapTests`).
* A target written back into the predicate range (re-entry) is not read again;
  the join sees only the frozen base rows (`ObservableMigration`).
* The naive live cursor on `1,2` writes `a` twice and then `b`, leaving
  `{'a':1,'b':1}`; the snapshot cursor writes `a` then `b`, leaving
  `{'a':2,'b':1}`.

## Memory budget

`budget=2` (the minimum) forces cursor identities, contributions and the plan
onto disk; every end-to-end scenario asserts the spilled run equals a
`budget=10_000` run on `(access, plan, affected, updated, final table)` while
`StageStats.peak_in_memory ≤ budget`.

## Running

Requirements: Python 3.11.6, standard library only. From the repository root:

```
python3 -m unittest discover -s tests -v
```

## Verification scope

Verified by actual execution of the tests above (50 tests, all passing):

* staging append/reverse-iteration, run merging, tie order, codec round-trip,
  `float` rejection, private-directory cleanup;
* frozen access order, index migration in both directions, key swap, re-entry
  into and exit from the predicate range;
* duplicate merges, int/Decimal equality, typed (`True` vs `1`) inequality,
  conflict withdrawal with sources, unknown target, unchanged-value accounting;
* plan ordering by first touch and budget independence at 2/3/4/8/64/512 and
  the large-budget end-to-end comparison.

Not covered: concurrency/transactions, persistence/recovery, `NULL` SQL
three-valued semantics (rows are `dict`s and predicates are Python callables),
multi-column indexes, and any real database or network interaction — all data
is synthetic and in-process.
