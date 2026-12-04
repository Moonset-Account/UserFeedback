"""Test/verification helpers: arrangement validator and brute-force oracle.

These are deliberately independent of the memoized DP in
:mod:`recovery_drill.solver`:

* :func:`validate_arrangement` checks every domain constraint on a planned
  roster or scenario result and returns a list of human-readable violations
  (empty list means valid);
* :func:`brute_max_fill` / :func:`brute_min_cost_full` enumerate *all*
  assignments with ``itertools.product``. They are exponential and only meant
  for tiny instances (roughly ``n <= 8`` guardians, ``m <= 6`` slots), where
  they serve as an oracle for the exact DP.
"""

from __future__ import annotations

from itertools import product
from typing import Sequence

from .model import DrillRequest
from .planner import RosterPlan, ScenarioPlan


def validate_arrangement(
    request: DrillRequest, result: RosterPlan | ScenarioPlan
) -> list[str]:
    """Validate a roster or scenario plan against every stated constraint."""
    violations: list[str] = []
    guardians_by_id = {g.id: g for g in request.guardians}
    conflict_pairs = set(request.conflicts)
    slots = request.slots()
    slot_by_id = {s.slot_id: s for s in slots}

    assigned_guardian: dict[str, str] = {}
    filled_slot_ids: set[str] = set()

    for sa in result.slot_assignments:
        slot = sa.slot
        if slot.slot_id not in slot_by_id:
            violations.append(f"unknown slot id {slot.slot_id!r}")
            continue
        canonical = slot_by_id[slot.slot_id]
        if (canonical.proof_type, canonical.index) != (slot.proof_type, slot.index):
            violations.append(f"slot {slot.slot_id!r} carries mismatched metadata")
        gid = sa.guardian_id
        if gid is None:
            continue
        filled_slot_ids.add(slot.slot_id)
        guardian = guardians_by_id.get(gid)
        if guardian is None:
            violations.append(
                f"{slot.slot_id}: guardian {gid!r} is not a confirmed guardian"
            )
            continue
        if slot.proof_type not in guardian.proof_types:
            violations.append(
                f"{slot.slot_id}: {gid} cannot present proof kind "
                f"{slot.proof_type!r} (has {sorted(guardian.proof_types)})"
            )
        if gid in assigned_guardian:
            violations.append(
                f"guardian {gid!r} assigned to both "
                f"{assigned_guardian[gid]!r} and {slot.slot_id!r} "
                "(one person, one position)"
            )
        else:
            assigned_guardian[gid] = slot.slot_id

    # Conflict constraints over the actually assigned guardians.
    assigned_ids = set(assigned_guardian)
    for a, b in conflict_pairs:
        if a in assigned_ids and b in assigned_ids:
            violations.append(
                f"conflicting guardians {a!r} and {b!r} both testify "
                f"({assigned_guardian[a]} and {assigned_guardian[b]})"
            )

    # Consistency between the mapping dict and the slot assignment list.
    if set(result.assignments.keys()) != filled_slot_ids:
        violations.append(
            "assignments mapping keys do not match filled slot assignments: "
            f"mapping={sorted(result.assignments)}, filled={sorted(filled_slot_ids)}"
        )
    for slot_id, gid in result.assignments.items():
        if assigned_guardian.get(gid) != slot_id:
            violations.append(
                f"assignments[{slot_id!r}]={gid!r} disagrees with slot list"
            )

    if isinstance(result, ScenarioPlan):
        if result.filled_positions != len(filled_slot_ids):
            violations.append(
                f"filled_positions={result.filled_positions} but "
                f"{len(filled_slot_ids)} slots are filled"
            )
        if result.max_fillable != result.filled_positions:
            violations.append(
                f"max_fillable={result.max_fillable} != "
                f"filled_positions={result.filled_positions}"
            )
        expected_feasible = len(filled_slot_ids) == result.total_positions
        if result.feasible != expected_feasible:
            violations.append(
                f"feasible={result.feasible} but coverage implies "
                f"feasible={expected_feasible}"
            )
    else:
        if len(filled_slot_ids) != len(slots):
            violations.append(
                f"roster arrangement fills {len(filled_slot_ids)}/{len(slots)} slots"
            )
        roster_set = set(result.roster_ids)
        used_set = set(assigned_guardian)
        if roster_set != used_set:
            violations.append(
                f"roster_ids {sorted(roster_set)} != used guardians "
                f"{sorted(used_set)}"
            )
        recomputed_cost = sum(
            guardians_by_id[gid].maintenance_cost for gid in used_set
        )
        if recomputed_cost != result.total_maintenance_cost:
            violations.append(
                f"total cost {result.total_maintenance_cost!r} != recomputed "
                f"{recomputed_cost!r}"
            )

    return violations


def _valid_combo(
    combo: Sequence[int], conflict_masks: Sequence[int]
) -> tuple[bool, set[int]]:
    used: set[int] = set()
    for guardian in combo:
        if guardian == -1:
            continue
        if guardian in used:
            return False, used
        for other in used:
            if (conflict_masks[guardian] >> other) & 1:
                return False, used
        used.add(guardian)
    return True, used


def brute_max_fill(
    cap_masks: Sequence[int], conflict_masks: Sequence[int], guardian_count: int
) -> tuple[int, tuple[int, ...]]:
    """Exhaustive oracle for :func:`max_fill_assignment`."""
    options: list[list[int]] = []
    for mask in cap_masks:
        opts = [-1]
        for g in range(guardian_count):
            if (mask >> g) & 1:
                opts.append(g)
        options.append(opts)
    best_count = -1
    best_combo: tuple[int, ...] = ()
    for combo in product(*options):
        ok, _ = _valid_combo(combo, conflict_masks)
        if not ok:
            continue
        count = sum(g != -1 for g in combo)
        if count > best_count:
            best_count = count
            best_combo = combo
    if best_count < 0:  # pragma: no cover - at least the all-skip combo exists
        best_count = 0
        best_combo = tuple(-1 for _ in cap_masks)
    return best_count, best_combo


def brute_min_cost_full(
    cap_masks: Sequence[int],
    conflict_masks: Sequence[int],
    costs: Sequence[object],
) -> tuple[bool, object, tuple[int, ...]]:
    """Exhaustive oracle for :func:`min_cost_full_assignment`."""
    options: list[list[int]] = []
    for mask in cap_masks:
        opts = [g for g in range(len(costs)) if (mask >> g) & 1]
        if not opts:
            return False, None, ()
        options.append(opts)
    best_cost: object = None
    best_combo: tuple[int, ...] = ()
    for combo in product(*options):
        ok, _ = _valid_combo(combo, conflict_masks)
        if not ok:
            continue
        cost: object = 0
        for g in combo:
            cost = cost + costs[g]  # type: ignore[operator]
        if best_cost is None or cost < best_cost:  # type: ignore[operator]
            best_cost = cost
            best_combo = combo
    if best_cost is None:
        return False, None, ()
    return True, best_cost, best_combo
