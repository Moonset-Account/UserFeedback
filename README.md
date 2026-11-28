# Batching GROUPS Window Operator (Python 3.11)

A stateful window operator that computes **GROUPS-frame** aggregates over
sorted, partitioned input that arrives in small batches. It handles the cases
the problem statement calls out:

* a batch boundary cuts **inside a peer group** (rows with equal sort key);
* one peer group is spread across **several batches**;
* a `following` (look-ahead) frame reaches the **partition tail**, so the
  operator only publishes those rows after the partition switch;
* the entire operator state can be **checkpointed**, JSON-serialised,
  restored and **replayed** without publishing a row twice or losing a
  candidate value.

Only additive, withdrawable aggregates are implemented: non-null `sum`,
`count`, and a retractable `min` backed by a lazily-deleted heap.

## Public API

| Name | Purpose |
| --- | --- |
| `GroupFrameSpec(preceding_groups, following_groups, exclusion, aggregates, ...)` | Immutable configuration. Validates offsets, exclusion mode and aggregate set. |
| `GroupsWindowOperator(spec)` | The stateful operator. |
| `op.push_batch({"partition": name, "rows": [...]})` | Feed one sorted batch; returns rows that just became final. A partition change ends the previous partition first. |
| `op.push(row)` / `op.start_partition(name)` / `op.end_partition()` / `op.finish()` | Single-row and manual lifecycle entry points. |
| `op.checkpoint()` / `op.checkpoint_json()` / `op.fingerprint()` | Snapshot of the complete state (plain JSON-able dict). |
| `GroupsWindowOperator.restore(payload)` | Rebuild an operator from a checkpoint. |
| `op.published_boundary` | `{"count", "digest", "last"}` — the exact publication frontier. |
| `op.pending_candidates` | Candidate values of not-yet-published rows. |
| `WindowOutput` | One published row: `row_id`, `partition`, `order_key`, `group_index`, `aggregates`, `frame`. |
| `iter_sorted_chunks(rows, chunk_sizes)` | Validate sort order and cut input into small batches (cuts may fall inside a peer group). |
| `run_batches(spec, batches)` | Convenience driver returning all outputs. |
| `run_with_checkpoint(spec, batches, cut)` | Two-phase run with a serialised checkpoint at `cut`. |
| `reference_window(spec, rows)` | Independent whole-partition oracle used by the tests. |
| `compare_outputs(actual, expected)` | List of mismatches (`[]` means equal). |
| `OrderedMultiset` | Withdrawable multiset; `add` / `discard` / `peek_min` / `snapshot`. |

Constants: `NO_OTHERS`, `CURRENT_ROW`, `GROUP`, `TIES`, `EXCLUSIONS`.

## Frame semantics

For a row in peer group `g`, with `P = preceding_groups` and `F = following_groups`:

```
lo = max(0, g - P)
hi = min(n_groups - 1, g + F)
frame = every row of groups lo .. hi
```

Offsets clamp at the partition edges like SQL `GROUPS`, and a forward offset
never crosses into the next partition. The frame always contains whole peer
groups, including peers that arrive in a later batch.

Exclusions remove values, not frame membership:

* `NO OTHERS` — nothing;
* `CURRENT ROW` — the current row only;
* `GROUP` — every row of `g`;
* `TIES` — the other rows of `g` (i.e. `g` minus the current row).

Aggregates ignore `None` values. `sum` is `None` when the frame has no non-null
value, `count` is the number of non-null values, `min` is `None` for an empty
non-null set.

## Publication rule

Rows are published in input order (a single cursor). A row is final once the
peer group at index `g + F` is **known complete**. A group becomes complete
when a row with a larger sort key arrives, or when the partition ends. This
means:

* if the look-ahead group has not arrived yet, nothing is finalised;
* a checkpoint taken mid-group keeps the open group and its candidate values;
* a partition switch completes the previous partition's last group, so its
  tail-look-ahead rows are published exactly once.

The implementation is incremental: instead of recomputing each frame, every
unpublished row keeps running `sum`/`count`/`min` candidates that are extended
when a new row lands inside its reach. `min` uses `OrderedMultiset`, whose lazy
deletion lets `GROUP`/`TIES` retract a value that was already accumulated.

## Running

From the repository root:

```bash
python3 -m unittest discover -s tests -v
python3 -I examples/three_batch_example.py
```

`examples/three_batch_example.py` prints the batch cuts, the publication
frontier after each batch, the per-row aggregates, and verifies both the
reference agreement and a checkpoint/replay cycle.

## Worked example: three-batch peer group, tail look-ahead

Input (already sorted; `p1` has groups key 5/9/12, `p2` has 3/5):

| partition | order_key | row_id | value |
| --- | --- | --- | --- |
| p1 | 5 | 1 | 2 |
| p1 | 5 | 2 | NULL |
| p1 | 5 | 3 | 4 |
| p1 | 9 | 4 | 10 |
| p1 | 9 | 5 | -1 |
| p1 | 12 | 6 | NULL |
| p1 | 12 | 7 | 5 |
| p2 | 3 | 8 | 7 |
| p2 | 3 | 9 | 1 |
| p2 | 5 | 10 | 3 |

Batches with sizes `[1, 1, 1, 1, 2, 1]`:

```
batch 0: p1 [(5,1)]          batch 4: p1 [(9,5),(12,6)]
batch 1: p1 [(5,2)]          batch 5: p1 [(12,7)]
batch 2: p1 [(5,3)]          batch 6: p2 [(3,8)]
batch 3: p1 [(9,4)]          batch 7: p2 [(3,9)]   batch 8: p2 [(5,10)]
```

The key-5 group is cut across batches 0–2; `following_groups=2` makes even
the last `p1` group part of rows 1–3's frame, so **nothing is published until
the `p1` → `p2` switch at batch 6**. Published aggregates
(preceding=0, following=2, no exclusion):

```
row  key  grp  frame rows       sum  count  min
  1    5    0  1,2,3,4,5,6,7     20      5   -1
  2    5    0  1,2,3,4,5,6,7     20      5   -1
  3    5    0  1,2,3,4,5,6,7     20      5   -1
  4    9    1  4,5,6,7           14      3   -1
  5    9    1  4,5,6,7           14      3   -1
  6   12    2  6,7                5      1    5
  7   12    2  6,7                5      1    5
  8    3    0  8,9,10            11      3    1
  9    3    0  8,9,10            11      3    1
 10    5    1  10                 3      1    3
```

These match `reference_window` over the whole partitions. A checkpoint after
batch 1 (inside the key-5 group) stores the two pending candidates; replaying
the remaining batches reproduces the same rows and the same digest
(`7a31b29b92…`). Row 1's frame ends at the `p1` tail and never reaches `p2`,
and every `p1` row — including tail-lookahead rows 6 and 7, whose frame would
otherwise extend past the partition — is published exactly once, at the
partition switch.

## Verification scope

Executed successfully with Python 3.11.6:

```bash
$ python3 -m unittest discover -s tests -v
Ran 59 tests ... OK
$ python3 -I examples/three_batch_example.py
matches whole-partition reference: yes
replay matches reference: yes
digests agree: True
$ python3 -I examples/stress_check.py
cases: 5314, failures: 0
```

Test modules:

* `tests/test_aggregates.py` — `OrderedMultiset` (duplicates, withdrawal,
  empty minimum), aggregate semantics, all four exclusions, clamping, and
  agreement with the reference across offset/exclusion/batch-size grids.
* `tests/test_batching.py` — the three-batch peer group, publication
  withholding, partition-switch tail flush, tied keys inside one batch, and
  input validation (unsorted rows, non-contiguous partitions, duplicate row
  ids, non-numeric values, malformed batches, bad chunk sizes).
* `tests/test_checkpoint.py` — checkpoint at **every** batch boundary with
  JSON round trip, mid-group candidate preservation, checkpoint after a
  partition close, published-boundary equality, malformed checkpoints,
  fingerprint sensitivity, and `run_with_checkpoint`.
* `tests/test_randomized.py` — 40 fixed seeds of random partitions, peer
  groups crossing cuts, `None`/negative values, random offsets/exclusions and
  a random checkpoint cut; compared against the reference each time.
* `tests/test_invariants.py` — bounded state retention over 60 groups, frame
  membership contains whole groups, group completion marks only the previous
  group, duplicate/out-of-order rejection after restore.
* `tests/test_edge_cases.py` — empty batches/partitions, single-row
  partitions, all-NULL input, float/negative values, maximum clamping, and
  the requirement to call `finish()` for the final partition's tail.

`examples/stress_check.py` is an extra harness outside the unittest run: 500
seeds of the randomised generator, each replayed with a checkpoint at every
batch boundary (5314 runs), zero mismatches against the reference.

Not covered / not claimed:

* no persistence backend, SQL engine, distributed shuffle or network I/O —
  the checkpoint is an in-memory dict/JSON string only;
* only `sum`, `count`, `min`; no `avg`, `max`, `stddev` or ordered-set
  aggregates;
* numeric values only (ints/floats); no decimals, dates or vectors;
* no claims about performance beyond the small synthetic datasets here.

## Layout

```
window_groups/
  __init__.py      public exports
  core.py          operator, checkpoint format, reference implementation
tests/
  _fixtures.py     synthetic datasets
  test_*.py        unittest suites
examples/
  three_batch_example.py   worked example with printed output
  stress_check.py          extended randomised harness
README.md
```
