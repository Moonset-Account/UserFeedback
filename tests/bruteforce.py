"""Exhaustive brute-force optimum used to cross-check the DP planner.

Deliberately written in the most direct (and permissive) way: at every
event the resident set may become ANY subset of the written versions
that contains the touched version and fits in memory, paying the fetch
cost of every newly entered version (free for a freshly written one).
Prefetching is allowed here; the DP planner forbids it, so agreement of
the two minima is strong evidence for the planner's dominance argument.
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

Event = Tuple[str, int]


def _bits(mask: int):
    while mask:
        lsb = mask & -mask
        yield lsb.bit_length() - 1
        mask ^= lsb


def brute_force_min_cost(
    events: Sequence[Event],
    sizes: Dict[int, int],
    costs: Dict[int, int],
    capacity: int,
) -> Optional[int]:
    events = list(events)
    versions = sorted(sizes)
    # All subsets of all versions that fit in memory, with their bytes.
    fitting = []
    for combo in range(1 << len(versions)):
        mask = 0
        total = 0
        for i, v in enumerate(versions):
            if combo >> i & 1:
                mask |= 1 << v
                total += sizes[v]
        if total <= capacity:
            fitting.append((mask, total))

    written = set()
    dp = {0: 0}
    for kind, v in events:
        if kind == "write":
            written.add(v)
        candidates = [
            mask
            for mask, _ in fitting
            if (mask >> v) & 1 and all((mask >> u) & 1 == 0 or u in written for u in versions)
        ]
        nd: Dict[int, int] = {}
        for mask, cost in dp.items():
            for nm in candidates:
                entered = nm & ~mask
                add = 0
                for u in _bits(entered):
                    if kind == "write" and u == v:
                        continue
                    add += costs[u]
                nc = cost + add
                if nc < nd.get(nm, float("inf")):
                    nd[nm] = nc
        dp = nd
        if not dp:
            return None
    return min(dp.values())
