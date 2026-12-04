"""Exact conflict-aware assignment engine (stdlib only).

Model
-----
* There are ``m`` ordered *slots* (proof positions) and ``n`` guardians.
* ``cap_masks[i]`` is a bitmask of guardian indices able to fill slot ``i``
  (guardian ``g`` can present the slot's proof kind).
* ``conflict_masks[g]`` is a bitmask of guardians that may never be assigned
  together with ``g`` (the conflict relation is undirected).

An assignment chooses at most one guardian per slot and at most one slot per
guardian; the set of chosen guardians must be an independent set of the
conflict graph.

The search is a memoized dynamic program over ``(slot_index, forbidden_mask)``.
The forbidden mask accumulates every already-used guardian together with the
conflict neighbourhood of every assigned guardian. Python arbitrary-precision
ints keep the masks compact; the state space is ``O(m * 2**n)`` in the worst
case and far smaller on the drill-planning instances this library targets.

Two entry points are provided:

* :func:`max_fill_assignment` -- the maximum number of slots that can be filled
  and one arrangement attaining that maximum (used for per-outage results and
  for the "maximum fillable positions" fallback);
* :func:`min_cost_full_assignment` -- among assignments filling *every* slot,
  the one with minimum sum of guardian maintenance costs (used for the
  cheapest standby roster). Ties are broken deterministically by guardian
  index at the earliest slot.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Sequence


@dataclass(frozen=True)
class MaxFillResult:
    """Result of a maximum-cardinality feasible assignment."""

    max_filled: int
    #: Guardian index chosen for each slot in solver order; -1 = left open.
    assignment: tuple[int, ...]


@dataclass(frozen=True)
class MinCostResult:
    """Result of a minimum-cost assignment covering every slot."""

    feasible: bool
    total_cost: object  # numeric sum of the selected guardians' costs
    #: Guardian index chosen for each slot; empty tuple when infeasible.
    assignment: tuple[int, ...]


def _ascending_bits(mask: int) -> list[int]:
    """Return the set bit indices of ``mask`` in ascending order."""
    indices: list[int] = []
    while mask:
        low = mask & -mask
        indices.append(low.bit_length() - 1)
        mask ^= low
    return indices


def max_fill_assignment(
    cap_masks: Sequence[int],
    conflict_masks: Sequence[int],
    guardian_count: int,
) -> MaxFillResult:
    """Find a maximum-cardinality conflict-free assignment.

    Every returned assignment satisfies capability, one-person-one-slot and
    conflict constraints, and its size equals the exact optimum.
    """
    slot_count = len(cap_masks)
    all_guardians = (1 << guardian_count) - 1

    # Process constrained slots first (fewest eligible guardians, then input
    # order) to keep the reachable memo-state space small. The DP is order
    # independent; the reconstructed assignment is mapped back to the caller's
    # slot order below.
    order = sorted(
        range(slot_count),
        key=lambda i: (cap_masks[i].bit_count(), i),
    )
    caps = [cap_masks[i] for i in order]

    @lru_cache(maxsize=None)
    def best_from(slot: int, forbidden: int) -> int:
        """Max additional filled slots for ``slot``..``slot_count-1``."""
        if slot == slot_count:
            return 0
        # Option 1: leave this slot unfilled.
        best = best_from(slot + 1, forbidden)
        # Option 2: assign an eligible, not-yet-forbidden guardian.
        candidates = caps[slot] & ~forbidden & all_guardians
        while candidates:
            low = candidates & -candidates
            candidates ^= low
            guardian = low.bit_length() - 1
            next_forbidden = forbidden | low | conflict_masks[guardian]
            value = 1 + best_from(slot + 1, next_forbidden)
            if value > best:
                best = value
        return best

    optimum = best_from(0, 0)

    # Reconstruct a deterministic optimal arrangement: at each slot, prefer
    # filling it when some optimal transition exists, choosing the smallest
    # guardian index (stable, input-order tie break).
    ordered_assignment: list[int] = [-1] * slot_count
    forbidden = 0
    for slot in range(slot_count):
        target = best_from(slot, forbidden)
        candidates = caps[slot] & ~forbidden & all_guardians
        chosen_guardian = -1
        chosen_forbidden = forbidden
        for guardian in _ascending_bits(candidates):
            bit = 1 << guardian
            next_forbidden = forbidden | bit | conflict_masks[guardian]
            if 1 + best_from(slot + 1, next_forbidden) == target:
                chosen_guardian = guardian
                chosen_forbidden = next_forbidden
                break
        if chosen_guardian != -1:
            ordered_assignment[slot] = chosen_guardian
            forbidden = chosen_forbidden
        # else: the skip transition is the unique optimal choice.

    assignment = [-1] * slot_count
    for ordered_index, original_slot in enumerate(order):
        assignment[original_slot] = ordered_assignment[ordered_index]

    return MaxFillResult(max_filled=optimum, assignment=tuple(assignment))


def min_cost_full_assignment(
    cap_masks: Sequence[int],
    conflict_masks: Sequence[int],
    costs: Sequence[object],
) -> MinCostResult:
    """Find the minimum-cost conflict-free assignment covering all slots.

    ``costs[g]`` is the non-negative maintenance cost of guardian ``g`` and is
    charged once when that guardian is used. Returns ``feasible=False`` (with
    an empty assignment) if no full assignment exists.
    """
    slot_count = len(cap_masks)
    guardian_count = len(costs)
    all_guardians = (1 << guardian_count) - 1
    infinity = float("inf")

    @lru_cache(maxsize=None)
    def min_cost_from(slot: int, forbidden: int) -> float:
        """Minimum extra cost to fill every slot ``slot``..end."""
        if slot == slot_count:
            return 0.0
        best: float = infinity
        candidates = cap_masks[slot] & ~forbidden & all_guardians
        while candidates:
            low = candidates & -candidates
            candidates ^= low
            guardian = low.bit_length() - 1
            next_forbidden = forbidden | low | conflict_masks[guardian]
            candidate_cost = costs[guardian] + min_cost_from(slot + 1, next_forbidden)  # type: ignore[operator]
            if candidate_cost < best:
                best = candidate_cost
        return best

    optimum = min_cost_from(0, 0)
    if optimum == infinity:
        return MinCostResult(feasible=False, total_cost=None, assignment=())

    # Reconstruct the lexicographically smallest optimal assignment in slot
    # order: at each slot pick the smallest guardian index among transitions
    # that attain the optimal remaining cost.
    assignment: list[int] = [-1] * slot_count
    forbidden = 0
    total_cost: object = 0
    for slot in range(slot_count):
        candidates = cap_masks[slot] & ~forbidden & all_guardians
        best_key: tuple[object, int] | None = None
        chosen_guardian = -1
        chosen_forbidden = forbidden
        for guardian in _ascending_bits(candidates):
            bit = 1 << guardian
            next_forbidden = forbidden | bit | conflict_masks[guardian]
            subtotal = costs[guardian] + min_cost_from(slot + 1, next_forbidden)  # type: ignore[operator]
            key = (subtotal, guardian)
            if best_key is None or key < best_key:
                best_key = key
                chosen_guardian = guardian
                chosen_forbidden = next_forbidden
        if chosen_guardian == -1:  # pragma: no cover - guarded by feasibility
            return MinCostResult(feasible=False, total_cost=None, assignment=())
        assignment[slot] = chosen_guardian
        forbidden = chosen_forbidden
        total_cost = total_cost + costs[chosen_guardian]  # type: ignore[operator]

    return MinCostResult(
        feasible=True,
        total_cost=total_cost,
        assignment=tuple(assignment),
    )
