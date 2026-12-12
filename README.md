# N07 reachability optimization

`N07.cpp` is the untouched published reference and same-machine benchmark.
The required task is to compute, for all 2700 ordered dependency nodes,
the number of distinct reachable earlier node IDs, excluding the node itself.
Duplicate edges in one dependency list and repeated convergence through
multiple diamond layers must not change the result.

## Implementation

- `src/n07_reach.hpp` — ordered bitset closure.
  - Node IDs are topological: every generated edge is `i -> j` with `j < i`.
  - Row `i` is a 2700-bit set stored as `uint64_t` words.
  - For each dependency `j`, insert `j` and OR row `j` into row `i`.
  - The answer is `popcount(row i)`.
  - Duplicate edges and merged paths are idempotent because set union is
    idempotent.
  - Complexity is `O((N + E) * ceil(N / 64))` word operations and
    `O(N * ceil(N / 64) + E)` memory.

- `src/solution.cpp` — N07-compatible executable. It preserves the reference
  CLI, deterministic `std::mt19937` graph generation, repeated benchmark loop,
  output header and fingerprint; only the timed reachability kernel is
  replaced.

- `tests/test_reachability.cpp` — boundary cases (empty graph, one node,
  isolated nodes, chains, duplicate lists and overlapping diamonds) plus
  3000 deterministic randomized ordered DAGs compared with a simple DFS
  oracle.

## Verification

Run from the project root:

```sh
/usr/local/bin/python3 verify.py
```

`verify.py` compiles the reference, optimized implementation and tests with
the local C++ compiler, runs the exactness tests, compares all 2700 result
values and fingerprints against `N07.cpp` across variants and seeds, and
measures the N07 benchmark median. It exits non-zero on any mismatch or
performance threshold violation. A JSON observation report is written to
`build/verify/verify-report.json`.

Representative local observation (Apple Clang 15, macOS x86_64, `-O2`):

- 3006 targeted/random oracle tests passed.
- 14/14 full result vectors and fingerprints matched.
- Headline variant `2`, seed `17`: paired benchmark medians were about
  `50-51 ms` for `N07.cpp` and `0.53-0.57 ms` for the optimized kernel;
  the observed ratio was about `0.011` (roughly 90x faster). The worst
  measured ratio across all required large-graph rounds was `0.0125`,
  comfortably below the required `0.20` one-fifth bound.
