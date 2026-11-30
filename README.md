# hll_merge — exact sparse/high-precision HyperLogLog folding & shard merge

A pure-standard-library Python 3.11 package for an aggregation service that
receives HyperLogLog reports from monitoring agents. Agents pick a register by
**registry index** (the leading `p` bits of a 64-bit hash) and record **rho** =
(number of zeros before the first 1 in the remaining `64 - p` bits) + 1, with an
all-zero suffix recorded as `64 - p + 1`. Agents report at two precision
generations for the same tenant, and low-traffic shards instead ship a
de-duplicated set of **fixed-width 64-bit hash values**. This package folds all
of those exactly into one agreed low-precision register array — assuming one
shared hash seed and one window — and merges shards.

No network access, no dependencies, no real targets: all hashes in the tests are
locally synthesised.

## Install & test

Requires Python 3.11.6. Nothing to install.

```bash
python3 -m unittest discover -s tests -v
```

## Public API

```python
from hll_merge import (
    hash64, placement, build_registers, fold_registers, fold_sparse,
    sparse_report, dense_report, report_from_registers,
    merge_reports, max_mergeable_precision, estimate,
    compare_with_direct, verify_merge_against_hashes,
    HLLPrecisionError, EXACT_REL_TOL, MergedSketch, ShardReport,
)
```

### Hash placement

| function | meaning |
|---|---|
| `hash64(value, seed="hll-merge") -> int` | stable 64-bit hash of bytes/str under a seed; used to synthesise test data |
| `placement(hash_value, p) -> (index, rho)` | registry-index placement described above |
| `build_registers(hashes, p) -> list[int]` | dense `HLL(p)` array via register-wise max of `rho`; de-duplicates input |

`rho` bounds: `1 <= rho <= 64 - p + 1`; an all-zero suffix maps to `64 - p + 1`.

### Exact folding

`fold_registers(registers, p_from, p_to) -> list[int]`

Folding removes `d = p_from - p_to` bucket-index bits. Those dropped bits become
the **leading** bits of the new suffix, so for each non-empty source bucket:

- dropped bits all zero → `rho_new = rho_old + d`
- dropped bits non-zero → `rho_new = d - bit_length(dropped) + 1`

`fold_sparse(hashes, p)` places raw full-width hashes directly, which is exactly
the fold target of any higher-precision build from the same hashes.

**Empty buckets are independent.** `rho == 0` means "no hash here" and is
skipped, not folded as if it were `rho = d`. This matters: treating empty
buckets as `d` would manufacture phantom leading zeros and inflate estimates.

Folding is exact — `fold_registers(build_registers(h, P), P, p) ==
build_registers(h, p)` — verified for all `1 <= p <= P` over random hash sets
(see `tests/test_merge.py::FoldTests`).

### Reports and merging

```python
sparse_report(shard_id, hashes, *, seed=None, window=None)          # low-traffic shard
dense_report(shard_id, hashes, precision, *, seed=None, window=None) # high-precision generation
report_from_registers(shard_id, registers, precision, hashes=None, *, seed=None, window=None)
```

`merge_reports(reports, p_low, *, replace=True) -> MergedSketch`

- Each live report is expressed at `p_low` exactly: dense reports fold down,
  sparse reports are placed directly.
- `p_low` may not exceed any live dense report's precision (folding cannot add
  index bits); the failure names the offending shard and the highest agreed
  precision. `max_mergeable_precision(reports)` returns that bound.
- With `replace=True` (default) a later report with the same `shard_id` is a new
  generation that **completely replaces** the earlier one. Consequently, if the
  shard that owned a register maximum is replaced by a report lacking that hash,
  the merged register — and the estimate — **can go down**. Use
  `replace=False` for plain accumulation, which is the contrast case.
- Reports whose non-`None` `seed` or `window` disagree are rejected, since
  folding across them is meaningless.
- `MergedSketch` exposes `.precision`, `.registers`, `.live_shards`,
  `.live_hashes` (the union of surviving hashes, or `None` if any live report
  shipped registers without provenance hashes), `.verifiable`, `.estimate()`.

`estimate(registers)` is the canonical HLL estimate with linear-counting and
64-bit large-range corrections; it is here for cross-checking only.

### Cross-checking against a direct build

```python
compare_with_direct(merged)                     # uses merged.live_hashes
verify_merge_against_hashes(reports, p_low, *, replace=True, rel_tol=EXACT_REL_TOL)
```

Both rebuild the sketch directly from the raw hashes that survive merging and
report `registers_equal`, `estimates_equal`, and both estimates.

## Verification scope

Covered by `tests/` (50 tests, all locally synthesised):

- placement: leading-bit index, rho definition, all-zero suffix, all-one hash,
  bound checks, invalid/boolean precision, seed scoping
- exact fold vs direct build at every `1 <= p <= P`; dropped-bit cases; empty
  bucket independence; multi-bucket max; upward-fold rejection
- sparse + mixed-generation dense merges matching direct builds across
  precision matrix `{3,5,6,8,10}` and `{4,5,6,8}`
- replacement: complete generation replacement, lower estimate, order
  sensitivity, multi-shard survival, exact surviving-hash provenance,
  every replacement arrangement agreeing with a direct build
- validation: seed/window mismatch, register-array sizing, sparse reports must
  carry hashes and dense reports must reproduce their registers, folding below
  a dense precision

Not modelled here (out of scope of this exercise): serialised payload formats,
seeded hashing used in production, and estimation algorithms beyond plain HLL.
