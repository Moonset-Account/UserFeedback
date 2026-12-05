"""Exact solver for bounded integer systems of linear ``<=`` rows.

The variable domains are inclusive integer intervals ``[lo_i, hi_i]``.
The solver is a complete backtracking search:

1. *Bound propagation* tightens every domain using the sound necessary
   condition obtained by replacing all other terms of a row with their
   minimum possible contribution.  A row whose own lower envelope exceeds
   its right-hand side is immediately infeasible.
2. If domains are not singleton, the unassigned variable with the smallest
   current domain (MRV) is branched on, trying every integer value.
3. At a leaf all variables are singleton and every row is checked exactly.

Dimension count is at most 10 and coordinates are small integers by the
problem statement; the search is exact (no heuristic incompleteness).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .constraints import LeRow

Bounds = Sequence[tuple[int, int]]
Fixes = dict[int, int] | None


@dataclass
class SolveStats:
    nodes: int = 0
    propagated_passes: int = 0


def _ceil_div(p: int, q: int) -> int:
    """Ceiling of ``p / q`` for ``q > 0``, exact for negative ``p``."""
    return (p + q - 1) // q


def propagate(domains: list[list[int]], rows: Sequence[LeRow], stats: SolveStats | None = None) -> bool:
    """Tighten domains in place until fixpoint. Return ``False`` on contradiction."""
    n = len(domains)
    changed = True
    while changed:
        changed = False
        if stats is not None:
            stats.propagated_passes += 1
        for row in rows:
            coeffs = row.coeffs
            rhs = row.rhs
            # Minimum contribution of each variable to this row.
            mins = [0] * n
            min_total = 0
            for i, c in enumerate(coeffs):
                lo, hi = domains[i]
                if c >= 0:
                    m = c * lo
                else:
                    m = c * hi  # c negative, largest x gives smallest product
                mins[i] = m
                min_total += m
            if min_total > rhs:
                return False

            for i, c in enumerate(coeffs):
                if c == 0:
                    continue
                lo_i, hi_i = domains[i]
                # Necessary condition: c*x_i + sum_{j != i} min_j <= rhs.
                other_min = min_total - mins[i]
                numerator = rhs - other_min  # c*x_i <= numerator
                if c > 0:
                    new_hi = numerator // c  # floor, exact for positive c
                    if new_hi < lo_i:
                        return False
                    if new_hi < hi_i:
                        domains[i][1] = new_hi
                        changed = True
                else:
                    cc = -c
                    # -cc*x_i <= numerator  <=>  cc*x_i >= -numerator
                    new_lo = _ceil_div(-numerator, cc)
                    if new_lo > hi_i:
                        return False
                    if new_lo > lo_i:
                        domains[i][0] = new_lo
                        changed = True
    return True


def _search(
    domains: list[list[int]],
    rows: Sequence[LeRow],
    stats: SolveStats,
    max_nodes: int | None,
) -> tuple[int, ...] | None:
    stats.nodes += 1
    if max_nodes is not None and stats.nodes > max_nodes:
        raise SolverNodeLimit(f"node limit {max_nodes} exceeded")

    if not propagate(domains, rows, stats):
        return None

    # Select an unassigned variable: smallest current domain (MRV), then
    # highest row participation, then lowest index for determinism.
    best_var = -1
    best_width = None
    best_participation = -1
    for i, (lo, hi) in enumerate(domains):
        if lo == hi:
            continue
        width = hi - lo
        participation = sum(1 for row in rows if row.coeffs[i] != 0)
        if (
            best_width is None
            or width < best_width
            or (width == best_width and participation > best_participation)
        ):
            best_var = i
            best_width = width
            best_participation = participation

    if best_var == -1:
        x = tuple(d[0] for d in domains)
        # Defensive exact check at the leaf.
        if all(row.holds(x) for row in rows):
            return x
        return None

    lo, hi = domains[best_var]
    for value in range(lo, hi + 1):
        child = [list(d) for d in domains]
        child[best_var] = [value, value]
        witness = _search(child, rows, stats, max_nodes)
        if witness is not None:
            return witness
    return None


class SolverNodeLimit(RuntimeError):
    """Raised when an optional node budget is exhausted (never by default)."""


def find_witness(
    rows: Iterable[LeRow],
    bounds: Bounds,
    fixes: Fixes = None,
    *,
    max_nodes: int | None = None,
    stats: SolveStats | None = None,
) -> tuple[int, ...] | None:
    """Return one satisfying integer vector, or ``None`` if infeasible.

    ``fixes`` optionally pins selected dimensions to exact values (used to
    enumerate the feasible values of the sensitive dimension).
    """
    rows = tuple(rows)
    n = len(bounds)
    domains: list[list[int]] = [[int(lo), int(hi)] for lo, hi in bounds]
    if fixes:
        for i, value in fixes.items():
            if not 0 <= i < n:
                raise IndexError(f"fix dimension {i} out of range [0, {n - 1}]")
            value = int(value)
            lo, hi = domains[i]
            if not lo <= value <= hi:
                return None
            domains[i] = [value, value]
    local_stats = stats if stats is not None else SolveStats()
    return _search(domains, rows, local_stats, max_nodes)


def is_feasible(rows: Iterable[LeRow], bounds: Bounds, fixes: Fixes = None) -> bool:
    """Exact satisfiability check."""
    return find_witness(rows, bounds, fixes) is not None
