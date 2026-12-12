# Classifier replay: smallest label reaching a frequency threshold

## Problem

Replay `n` integer class IDs into per-label frequencies, then answer `q`
threshold queries. Each query returns the **smallest** label whose count
reaches the threshold, or `-1` if no label does. Threshold `0` is legal: a
label that never appeared still qualifies (count 0), so the answer for `t = 0`
is label `0` whenever at least one label exists. Answers are returned in
request order, ties go to the smallest label, and heavily skewed distributions
must stay exact. Counting + querying must take at most **one quarter** of the
shipped reference's time on the same machine.

Production workload: 700 labels, 270000 IDs, 52000 thresholds.

## Key observation

The answer for a threshold only depends on the **prefix maximum** of the
frequencies:

```
P[l] = max(counts[0..l])          (non-decreasing in l)
answer(t) = first l with P[l] >= t, or -1 if t > P[m-1]
```

Exactness holds even under extreme skew: if `l` is the first index whose
prefix maximum reaches `t`, that maximum is necessarily `counts[l]` itself,
since any earlier index would otherwise already have reached `t`.

Invert `P` once instead of scanning per query. When visiting labels in
increasing order, label `l` owns the contiguous threshold range
`(previous_max, counts[l]]`, so filling those ranges in order gives every
answer in `O(max_count + m)` total. Every query is then one table lookup.

- Dense path (default): table of `max_count + 1` entries. Since the counts
  come from replaying `n` IDs, `max_count <= n`, so the table is `O(n)`.
- Sparse path (counts above `kDenseLimit = 1 << 21`): keep prefix maxima,
  answer by binary search, `O(m)` memory, `O(log m)` per query. This only
  guards hand-fed pathological counts; the real workload never leaves the
  dense path.

`t <= 0` is answered as `0` for any non-empty label set, and `t > max_count`
as `-1`, both before touching either structure.

Complexity: `O(n + m + q)` time for the production fixture, `O(n)` memory.

## Files

| File | Role |
| --- | --- |
| `N15.cpp` | Shipped reference, left byte-for-byte untouched (baseline + oracle) |
| `min_label_index.hpp` | Counts → answer index; dense table with sparse fallback |
| `solution.cpp` | Drop-in `bench`-compatible driver, same CLI as `N15.cpp` |
| `test_index.cpp` | Edge-case + randomized differential harness (brute-force oracle) |
| `verify.py` | Local verification entry point |

`solution.cpp` keeps the exact `N15.cpp` CLI and output contract
(`variant seed repeats [values|all]` → `count fingerprint median_ms [answers]`),
so the two binaries are directly comparable and share the same workload
generator. The closure reuses its count/index buffers across repeats, so the
timing loop does no per-call allocation.

## Running

```sh
/usr/local/bin/python3 verify.py
```

It compiles `N15.cpp`, `solution.cpp` and `test_index.cpp` with the
system compiler (`-O2 -std=c++17`, honoring `$CXX`), then:

1. **Edge cases / differential** — degenerate label sets (0 and 1 labels),
   never-seen labels, threshold 0, exact ties, late first hit, extreme skew,
   thresholds at `INT_MAX`, both storage paths agreeing on 100 random
   shapes, and 400 randomized distributions checked against a brute-force
   linear-scan oracle.
2. **Correctness vs reference** — full answer sequences (count,
   fingerprint, every value) compared for all 3 variants × 7 seeds.
3. **Performance** — production variants 1 and 2, 4 seeds, 15 repeats × 5
   trials, medians compared against the reference baseline measured in the
   same run; fails if the ratio exceeds 0.25.

Exit code 0 only if everything passes.

## Observed results (this machine, clang++ -O2)

Correctness: 21/21 comparisons byte-identical (fingerprints match the
reference on every seed).

Performance, median counting+query time, ratio to reference:

| variant | reference | solution | ratio |
| --- | --- | --- | --- |
| 1 (seed 17) | ~5.0–6.0 ms | ~0.33–0.67 ms | 0.064–0.110 |
| 2 (seed 17) | ~3.1–3.5 ms | ~0.29–0.31 ms | 0.091–0.097 |

Across other seeds the production ratios stay in the 0.06–0.11 band, roughly
a 10–15× speedup and comfortably under the required 0.25. The leftover
solution time is dominated by the mandatory pass over the 270000 IDs; the
query phase is a flat table lookup per threshold.

The tiny smoke fixture (variant 0, 130 IDs) is allocation-bound at
microsecond scale; it runs at roughly 0.4× the reference, still ahead, but it
is not a production-size measurement.
