# N01 — rectangle-stamp feature heatmap

Optimized re-implementation of the workload defined by the published reference
`N01.cpp` (kept unmodified in this directory).

## Workload

- 320×320 feature grid, 640 replaceable stamp slots, 2400 rounds.
- Each round replaces the rectangle held by one slot, then reads the summed
  value of all live rectangles covering each of 70 query points, in arrival
  order (168000 signed readings in total).
- Stamps may start outside the grid (`x = -8`) or extend past the far edge;
  the reference only tests `x <= px < X`, so the correct semantics is the
  rectangle clipped to the grid.
- The smoke variant (`kind = 0`) is 16×16 / 12 slots / 32 rounds / 4 points.

## Implementation (`solution.cpp`, `common.hpp`)

The grid is kept in a 2D difference Fenwick tree. Replacing a stamp is
"remove its old clipped footprint, add its new clipped footprint" — exactly the
same footprint for removal and insertion, so no stale contribution can survive
a replacement, including a negative one or a box crossing the grid edge. A read
is one O(log²side) prefix sum.

Complexity is O((rounds + reads)·log²side), independent of the number of live
stamps; the reference is O(slots·reads).

Measured on this machine (Apple M1 Pro, clang -O2, single thread): ~4.6 ms
against ~180 ms for the reference, about 2.6 % of the reference time (the
requirement is at most 1/6).

## Verification

```
/usr/local/bin/python3 verify.py          # full run (~45 s)
/usr/local/bin/python3 verify.py --quick  # fewer seeds
```

`verify.py` builds the reference and the implementation, then checks:

1. command-line contract (count, fingerprint, leading-values line,
   defaults), identical to `N01.cpp`;
2. every reading for 8 seeds × both variants against the reference — 1344000
   signed readings, each replacement and the final assembly included;
3. determinism across repeated runs;
4. adversarial cases: stamps crossing the grid edge, the same slot replaced on
   every round, negative old contributions, degenerate rectangles;
5. single-threaded time, replacement updates and result assembly included,
   within 1/6 of the reference median.

It exits non-zero on any failure. `negative_control.py` re-runs the checks on a
deliberately buggy copy (old stamp never removed, new stamp not clipped) to show
the gate actually fires.
