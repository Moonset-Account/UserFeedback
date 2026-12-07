"""Independent oracles used by the test suite.

These are deliberately written as separate, straightforward implementations
rather than reusing :mod:`blocksolve` internals:

* :func:`dense_reference_solve` expands the block system into one dense
  ``n*d`` matrix and solves it with an independent Gauss-Jordan elimination.
* :func:`brute_force_min_solves` searches the slot state graph with explicit
  ``frozenset`` states and a Dijkstra cost on block-solve count.
"""

from __future__ import annotations

import heapq
from fractions import Fraction
from typing import Sequence

from blocksolve.system import BlockSystem


def gauss_jordan_solve_dense(
    a: Sequence[Sequence[int]], b: Sequence[Sequence[int]]
) -> list[list[Fraction]]:
    """Solve dense ``A X = B`` exactly with Gauss-Jordan elimination."""
    n = len(a)
    q = len(b[0]) if b else 0
    aug = [[Fraction(a[i][j]) for j in range(n)] + [Fraction(b[i][k]) for k in range(q)]
           for i in range(n)]
    for col in range(n):
        pivot = next(r for r in range(col, n) if aug[r][col] != 0)
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        pv = aug[col][col]
        aug[col] = [v / pv for v in aug[col]]
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor:
                aug[r] = [aug[r][c] - factor * aug[col][c] for c in range(n + q)]
    return [[aug[i][n + k] for k in range(q)] for i in range(n)]


def dense_reference_solve(system: BlockSystem) -> dict[tuple[int, int, int], Fraction]:
    """Return every component of the full system via a dense exact solve."""
    n, d, q = system.n, system.block_size, system.rhs_columns
    size = n * d
    a = [[0] * size for _ in range(size)]
    for i in range(n):
        for j in range(n):
            cell = system.blocks[i][j]
            if cell is None:
                continue
            for r in range(d):
                for c in range(d):
                    a[i * d + r][j * d + c] = int(cell[r][c])
    b = [[0] * q for _ in range(size)]
    for i in range(n):
        for r in range(d):
            for c in range(q):
                b[i * d + r][c] = system.rhs_blocks[i][r][c]
    x = gauss_jordan_solve_dense(a, b)
    return {
        (block, row, col): x[block * d + row][col]
        for block in range(n)
        for row in range(d)
        for col in range(q)
    }


def brute_force_min_solves(
    system: BlockSystem, requested_blocks: Sequence[int], slots: int
) -> int | None:
    """Exact minimum number of block solves; ``None`` if no schedule exists."""
    closure = tuple(sorted(system.closure(list(requested_blocks))))
    deps = {i: tuple(system.deps[i]) for i in closure}
    goal = frozenset(requested_blocks)
    start = (frozenset(), frozenset())
    dist: dict[tuple[frozenset[int], frozenset[int]], int] = {start: 0}
    pq: list[tuple[int, int, tuple[frozenset[int], frozenset[int]]]] = [(0, 0, start)]
    seq = 0
    while pq:
        cost, _tie, (resident, ever) = heapq.heappop(pq)
        state = (resident, ever)
        if dist.get(state) != cost:
            continue
        if goal <= ever:
            return cost
        neighbours: list[tuple[tuple[frozenset[int], frozenset[int]], int]] = [
            ((resident - {j}, ever), cost) for j in resident
        ]
        if len(resident) < slots:
            for block in closure:
                if block in resident:
                    continue
                if all(dep in resident for dep in deps[block]):
                    neighbours.append(
                        ((resident | {block}, ever | {block}), cost + 1)
                    )
        for nxt, nc in neighbours:
            if nc < dist.get(nxt, 10**9):
                dist[nxt] = nc
                seq += 1
                heapq.heappush(pq, (nc, seq, nxt))
    return None


def legal_trace_invariants(plan, system: BlockSystem) -> list[str]:
    """Check all slot/retain/release invariants of a plan; return problems."""
    problems: list[str] = []
    slots = plan.slots
    resident: set[int] = set()
    solved_counts: dict[int, int] = {}
    for step in plan.steps:
        # Released blocks must have been resident at the macro start... note
        # releases are grouped before the step's solve and mutate the set.
        for rel in step.released:
            if rel not in resident and rel not in step.resident_before:
                problems.append(f"step {step.step}: released {rel} not resident before")
        before = set(step.resident_before)
        if before != resident:
            problems.append(
                f"step {step.step}: resident_before {sorted(before)} != replay {sorted(resident)}"
            )
        mid = set(step.resident_at_execute)
        expected_mid = before - set(step.released)
        if mid != expected_mid:
            problems.append(
                f"step {step.step}: resident_at_execute {sorted(mid)} != "
                f"before-released {sorted(expected_mid)}"
            )
        for dep in step.dependencies:
            if dep not in mid:
                problems.append(f"step {step.step}: dependency {dep} missing at execute")
        if step.executed in mid:
            problems.append(f"step {step.step}: executed block already resident")
        if len(mid) >= slots:
            problems.append(f"step {step.step}: no free slot for executed block")
        after = set(step.retained)
        expected_after = mid | {step.executed}
        if after != expected_after:
            problems.append(
                f"step {step.step}: retained {sorted(after)} != execute+block "
                f"{sorted(expected_after)}"
            )
        if len(after) > slots:
            problems.append(f"step {step.step}: retained set exceeds slot count")
        resident = after
        solved_counts[step.executed] = solved_counts.get(step.executed, 0) + 1
    # Action-level consistency of counts.
    if plan.solve_count != sum(solved_counts.values()):
        problems.append("plan.solve_count disagrees with steps")
    if plan.release_count != sum(len(s.released) for s in plan.steps):
        problems.append("plan.release_count disagrees with steps")
    return problems
