"""Offline minimum-cost residency planner for historical weight versions.

Given a known read/write trace over weight versions, a byte size and a
transfer cost per version, and a fixed memory capacity, compute the
minimum total transfer cost needed to keep every read served from
resident memory.

Cost model
----------
* A ``write`` materialises a new version locally: it enters residency
  for free.
* Evicting a version that is never read again is free.
* Evicting a version that is read again later costs ``costs[version]``
  once per evict-and-fetch-back cycle; the cost is charged when the
  version is fetched back into memory.

Optimality notes
----------------
Eviction itself is free and only re-fetching costs, so an eviction can
always be deferred to the moment memory is actually needed without
changing the total cost.  Likewise, prefetching a version before it is
needed cannot reduce the number of evict/fetch cycles.  Hence an optimal
schedule only needs to consider, at each event, which currently resident
versions to drop to make room for the one the event needs.  The dynamic
program below searches exactly those decisions, with the resident set as
state (feasible for the targeted regime of at most ~12 versions).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

WRITE = "write"
READ = "read"

Event = Tuple[str, int]


def write(version: int) -> Event:
    """Trace event: the stage updates its weights, creating ``version``."""
    return (WRITE, version)


def read(version: int) -> Event:
    """Trace event: a forward/backward/recompute reads ``version``."""
    return (READ, version)


@dataclass(frozen=True)
class Step:
    """One planned event with the residency decision taken for it."""

    kind: str                 # WRITE or READ
    version: int              # version the event touches
    fetched: Tuple[int, ...]  # versions entering memory at this step
    evicted: Tuple[int, ...]  # versions moved out at this step
    resident: frozenset       # resident versions after this step
    resident_bytes: int       # bytes resident after this step


@dataclass(frozen=True)
class Plan:
    """Result of :func:`plan_transfers`."""

    feasible: bool
    total_cost: Optional[int]  # None when infeasible
    steps: Tuple[Step, ...]
    peak_resident_bytes: int
    capacity: int


def _bits(mask: int) -> Iterable[int]:
    while mask:
        lsb = mask & -mask
        yield lsb.bit_length() - 1
        mask ^= lsb


def plan_transfers(
    events: Sequence[Event],
    sizes: Dict[int, int],
    costs: Dict[int, int],
    capacity: int,
) -> Plan:
    """Compute a minimum-total-transfer-cost residency schedule.

    ``events`` is a sequence of ``write(v)`` / ``read(v)`` pairs; each
    version must be written exactly once before any read.  ``sizes`` and
    ``costs`` map version ids to bytes and to the price of one
    evict-and-fetch-back cycle.  ``capacity`` is the memory budget in
    bytes that the resident set must never exceed.
    """
    events = list(events)
    written = set()
    for kind, version in events:
        if kind == WRITE:
            if version in written:
                raise ValueError(f"version {version} is written more than once")
            if version not in sizes:
                raise KeyError(f"missing size for version {version}")
            if version not in costs:
                raise KeyError(f"missing transfer cost for version {version}")
            written.add(version)
        elif kind == READ:
            if version not in written:
                raise ValueError(f"version {version} is read before being written")
        else:
            raise ValueError(f"unknown event kind {kind!r}")
    for version in written:
        if sizes[version] < 0 or costs[version] < 0:
            raise ValueError("sizes and transfer costs must be non-negative")
    if capacity < 0:
        raise ValueError("capacity must be non-negative")

    infeasible = Plan(
        feasible=False,
        total_cost=None,
        steps=(),
        peak_resident_bytes=0,
        capacity=capacity,
    )
    if any(sizes[v] > capacity for v in written):
        return infeasible

    mask_bytes: Dict[int, int] = {0: 0}

    def bytes_of(mask: int) -> int:
        if mask not in mask_bytes:
            lsb = mask & -mask
            mask_bytes[mask] = bytes_of(mask ^ lsb) + sizes[lsb.bit_length() - 1]
        return mask_bytes[mask]

    inf = float("inf")
    # dp[mask] = minimum cost to finish the processed prefix with exactly
    # `mask` resident.  parents[i][mask] = (previous mask, evicted mask).
    dp: Dict[int, int] = {0: 0}
    parents: List[Dict[int, Tuple[int, int]]] = []

    for kind, version in events:
        bit = 1 << version
        nd: Dict[int, int] = {}
        parent: Dict[int, Tuple[int, int]] = {}

        def relax(mask: int, prev: int, evicted: int, cost: int) -> None:
            if cost < nd.get(mask, inf):
                nd[mask] = cost
                parent[mask] = (prev, evicted)

        for mask, cost in dp.items():
            if kind == READ and mask & bit:
                # Already resident: keeping everything is never worse
                # (evictions can be deferred to when room is needed).
                relax(mask, mask, 0, cost)
                continue
            add = 0 if kind == WRITE else costs[version]
            overflow = bytes_of(mask) + sizes[version] - capacity
            # Choose which resident versions to evict to make room.
            evict = mask
            while True:
                if bytes_of(evict) >= overflow:
                    relax((mask & ~evict) | bit, mask, evict, cost + add)
                if evict == 0:
                    break
                evict = (evict - 1) & mask

        if not nd:
            return infeasible
        dp = nd
        parents.append(parent)

    best_mask = min(dp, key=lambda m: dp[m])
    total_cost = dp[best_mask]

    steps: List[Step] = []
    mask = best_mask
    for i in range(len(events) - 1, -1, -1):
        kind, version = events[i]
        prev, evicted = parents[i][mask]
        fetched = () if (prev >> version) & 1 else (version,)
        steps.append(
            Step(
                kind=kind,
                version=version,
                fetched=fetched,
                evicted=tuple(sorted(_bits(evicted))),
                resident=frozenset(_bits(mask)),
                resident_bytes=bytes_of(mask),
            )
        )
        mask = prev
    steps.reverse()

    peak = max((step.resident_bytes for step in steps), default=0)
    return Plan(
        feasible=True,
        total_cost=total_cost,
        steps=tuple(steps),
        peak_resident_bytes=peak,
        capacity=capacity,
    )
