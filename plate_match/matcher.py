"""Small-scale matching of physical nameplate holes against tooling batches.

The matcher is deliberately exhaustive: problem instances are small, so a
depth-first search over real holes with strong pruning is enough and makes
every feasible correspondence enumerable (needed to report which real-hole
assignments are uniquely determined).

Search invariants for a fixed orientation:

1. Every real hole is assigned to a distinct labeled hole (injective).
   Labeled holes may stay unused, representing holes that were not punched
   through on the recovered plate.
2. All pairings imply the same common translation ``(tx, ty)``:
   ``real_center == rotated_label_center + (tx, ty)``.
3. Per-pairing wear intervals
   ``[diameter_low - nominal, diameter_high - nominal]`` have a non-empty
   global intersection, giving the feasible common wear range.
4. Two pairings must not demand opposite wear directions (one wholly above
   zero, the other wholly below zero).  This is also implied by an empty wear
   intersection, but the statement names it explicitly, so it is checked and
   reported as its own exclusion reason.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Set, Tuple

from .model import (
    BatchMatchResult,
    Exclusion,
    HolePairing,
    Interval,
    LabeledHole,
    MatchSolution,
    RealHole,
    REASON_EMPTY_WEAR_INTERSECTION,
    REASON_NO_INJECTIVE_ASSIGNMENT,
    REASON_OPPOSITE_WEAR_DIRECTION,
    REASON_TRANSLATION_MISMATCH,
    ToolingBatch,
    WearDirection,
)
from .orientation import DEFAULT_ORIENTATIONS, Orientation


def wear_interval_for(label: LabeledHole, real: RealHole) -> Interval:
    """Feasible common-wear interval for one candidate pairing."""
    return Interval(
        real.diameter_low - label.diameter,
        real.diameter_high - label.diameter,
    )


def wear_direction_for(interval: Interval, tol: float = 1e-12) -> WearDirection:
    """Classify the sign of a pairing's feasible wear interval."""
    if interval.low > tol:
        return WearDirection.POSITIVE
    if interval.high < -tol:
        return WearDirection.NEGATIVE
    return WearDirection.NEUTRAL


def evaluate_pairing(
    label: LabeledHole, real: RealHole, tol: float = 1e-12
) -> HolePairing:
    """Build the pairing description for a single label/real candidate."""
    interval = wear_interval_for(label, real)
    return HolePairing(
        real_id=real.real_id,
        label=label.label,
        wear_interval=interval,
        wear_direction=wear_direction_for(interval, tol),
    )


def check_wear_compatibility(
    pairings: Sequence[HolePairing], tol: float = 1e-12
) -> Tuple[bool, Optional[Interval], Optional[str]]:
    """Validate the common-wear constraints for a full set of pairings.

    Returns ``(ok, intersection_interval, reason)``.  ``reason`` is one of
    :data:`REASON_OPPOSITE_WEAR_DIRECTION` or
    :data:`REASON_EMPTY_WEAR_INTERSECTION` on failure.
    """
    if not pairings:
        raise ValueError("at least one pairing is required")

    has_positive = any(p.wear_direction == WearDirection.POSITIVE for p in pairings)
    has_negative = any(p.wear_direction == WearDirection.NEGATIVE for p in pairings)
    if has_positive and has_negative:
        return False, None, REASON_OPPOSITE_WEAR_DIRECTION

    intersection = Interval.intersect(
        (p.wear_interval for p in pairings), tol=tol
    )
    if intersection is None:
        return False, None, REASON_EMPTY_WEAR_INTERSECTION
    return True, intersection, None


def _aggregate(
    batch_id: str,
    solutions: List[MatchSolution],
    exclusions: List[Exclusion],
    real_holes: Sequence[RealHole],
    tol: float,
) -> BatchMatchResult:
    if not solutions:
        return BatchMatchResult(
            batch_id=batch_id,
            feasible=False,
            solutions=(),
            determined={},
            ambiguous=tuple(real.real_id for real in real_holes),
            tx_range=None,
            ty_range=None,
            wear_range=None,
            exclusions=tuple(_dedupe_exclusions(exclusions)),
        )

    assignments: Dict[str, Set[str]] = {real.real_id: set() for real in real_holes}
    tx_values: List[float] = []
    ty_values: List[float] = []
    wear_low: List[float] = []
    wear_high: List[float] = []
    for solution in solutions:
        tx_values.append(solution.tx)
        ty_values.append(solution.ty)
        wear_low.append(solution.wear_interval.low)
        wear_high.append(solution.wear_interval.high)
        for pairing in solution.pairings:
            assignments[pairing.real_id].add(pairing.label)

    determined = {
        real_id: next(iter(labels))
        for real_id, labels in assignments.items()
        if len(labels) == 1
    }
    ambiguous = tuple(
        real_id for real_id, labels in assignments.items() if len(labels) > 1
    )

    tx_range = Interval(min(tx_values), max(tx_values))
    ty_range = Interval(min(ty_values), max(ty_values))
    wear_range = Interval(min(wear_low), max(wear_high))
    # A point range is still a valid closed interval; widen nothing.
    return BatchMatchResult(
        batch_id=batch_id,
        feasible=True,
        solutions=tuple(solutions),
        determined=determined,
        ambiguous=ambiguous,
        tx_range=tx_range,
        ty_range=ty_range,
        wear_range=wear_range,
        exclusions=tuple(_dedupe_exclusions(exclusions)),
    )


def _dedupe_exclusions(exclusions: List[Exclusion]) -> List[Exclusion]:
    seen: Set[tuple] = set()
    unique: List[Exclusion] = []
    for exclusion in exclusions:
        key = (
            exclusion.orientation_name,
            exclusion.reason,
            exclusion.detail,
            exclusion.real_ids,
        )
        if key not in seen:
            seen.add(key)
            unique.append(exclusion)
    return unique


def _search_orientation(
    batch: ToolingBatch,
    real_holes: Sequence[RealHole],
    orientation: Orientation,
    tol: float,
    exclusions: List[Exclusion],
) -> List[MatchSolution]:
    # Rotated labeled centers, index-aligned with batch.holes.
    rotated = [orientation.rotate(hole.x, hole.y) for hole in batch.holes]

    # Candidate labels per real hole, precomputed with wear-direction info.
    candidates: List[List[HolePairing]] = []
    for real in real_holes:
        per_real: List[HolePairing] = []
        for index, label in enumerate(batch.holes):
            per_real.append(evaluate_pairing(label, real, tol))
        candidates.append(per_real)

    solutions: List[MatchSolution] = []
    n_real = len(real_holes)

    def dfs(
        depth: int,
        used_labels: Set[int],
        fixed_tx: Optional[float],
        fixed_ty: Optional[float],
        chosen: List[Tuple[int, HolePairing]],
    ) -> None:
        if depth == n_real:
            pairings = tuple(pairing for _, pairing in chosen)
            ok, wear_interval, reason = check_wear_compatibility(pairings, tol)
            if not ok:
                involved = tuple(pairing.real_id for pairing in pairings)
                exclusions.append(
                    Exclusion(
                        orientation_name=orientation.name,
                        reason=reason,
                        detail=(
                            "opposite wear directions required"
                            if reason == REASON_OPPOSITE_WEAR_DIRECTION
                            else "per-pairing wear intervals do not intersect"
                        ),
                        real_ids=involved,
                    )
                )
                return
            solutions.append(
                MatchSolution(
                    orientation_name=orientation.name,
                    tx=fixed_tx,
                    ty=fixed_ty,
                    wear_interval=wear_interval,
                    pairings=pairings,
                )
            )
            return

        real = real_holes[depth]
        local_options = candidates[depth]
        extended = False
        for label_index, pairing in enumerate(local_options):
            if label_index in used_labels:
                continue
            rx, ry = rotated[label_index]
            tx = real.x - rx
            ty = real.y - ry
            if fixed_tx is not None:
                if abs(tx - fixed_tx) > tol or abs(ty - fixed_ty) > tol:
                    exclusions.append(
                        Exclusion(
                            orientation_name=orientation.name,
                            reason=REASON_TRANSLATION_MISMATCH,
                            detail=(
                                f"real hole {real.real_id!r} -> label "
                                f"{pairing.label!r} implies offset "
                                f"({tx:.6g}, {ty:.6g}), conflicting with "
                                f"({fixed_tx:.6g}, {fixed_ty:.6g})"
                            ),
                            real_ids=(real.real_id,),
                        )
                    )
                    continue
            # Prune on wear direction before recursing: a positive-only and
            # negative-only pairing can never share a common wear value.
            if pairing.wear_direction in (
                WearDirection.POSITIVE,
                WearDirection.NEGATIVE,
            ):
                conflict_id = _opposite_direction_conflict(chosen, pairing)
                if conflict_id is not None:
                    exclusions.append(
                        Exclusion(
                            orientation_name=orientation.name,
                            reason=REASON_OPPOSITE_WEAR_DIRECTION,
                            detail=(
                                f"real hole {real.real_id!r} -> label "
                                f"{pairing.label!r} requires "
                                f"{pairing.wear_direction.value} wear while "
                                f"real hole {conflict_id!r} requires the "
                                "opposite sign"
                            ),
                            real_ids=tuple(
                                sorted((real.real_id, conflict_id))
                            ),
                        )
                    )
                    continue
            # Prune on partial wear-interval intersection.
            partial_intervals = [p.wear_interval for _, p in chosen]
            partial_intervals.append(pairing.wear_interval)
            if Interval.intersect(partial_intervals, tol=tol) is None:
                exclusions.append(
                    Exclusion(
                        orientation_name=orientation.name,
                        reason=REASON_EMPTY_WEAR_INTERSECTION,
                        detail=(
                            f"adding real hole {real.real_id!r} -> label "
                            f"{pairing.label!r} empties the common wear "
                            "intersection"
                        ),
                        real_ids=(real.real_id,),
                    )
                )
                continue

            next_used = set(used_labels)
            next_used.add(label_index)
            next_chosen = chosen + [(label_index, pairing)]
            extended = True
            dfs(
                depth + 1,
                next_used,
                tx if fixed_tx is None else fixed_tx,
                ty if fixed_ty is None else fixed_ty,
                next_chosen,
            )
        if not extended and depth < n_real:
            exclusions.append(
                Exclusion(
                    orientation_name=orientation.name,
                    reason=REASON_NO_INJECTIVE_ASSIGNMENT,
                    detail=(
                        f"no unused labeled hole can host real hole "
                        f"{real.real_id!r} while keeping the common offset"
                    ),
                    real_ids=(real.real_id,),
                )
            )

    dfs(0, set(), None, None, [])
    return solutions


def _opposite_direction_conflict(
    chosen: List[Tuple[int, HolePairing]], candidate: HolePairing
) -> Optional[str]:
    if candidate.wear_direction == WearDirection.POSITIVE:
        wanted = WearDirection.NEGATIVE
    elif candidate.wear_direction == WearDirection.NEGATIVE:
        wanted = WearDirection.POSITIVE
    else:
        return None
    for _, pairing in chosen:
        if pairing.wear_direction == wanted:
            return pairing.real_id
    return None


def _validate_inputs(
    batches: Sequence[ToolingBatch],
    real_holes: Sequence[RealHole],
    orientations: Sequence[Orientation],
) -> None:
    if not batches:
        raise ValueError("at least one candidate batch is required")
    batch_ids = [batch.batch_id for batch in batches]
    if len(set(batch_ids)) != len(batch_ids):
        raise ValueError(f"duplicate batch ids: {batch_ids}")
    if not real_holes:
        raise ValueError("at least one real hole is required")
    real_ids = [real.real_id for real in real_holes]
    if len(set(real_ids)) != len(real_ids):
        raise ValueError(f"duplicate real hole ids: {real_ids}")
    if not orientations:
        raise ValueError("at least one orientation is required")


def match_batch(
    batch: ToolingBatch,
    real_holes: Sequence[RealHole],
    orientations: Sequence[Orientation] = DEFAULT_ORIENTATIONS,
    tol: float = 1e-9,
) -> BatchMatchResult:
    """Enumerate every feasible matching of ``real_holes`` onto one batch."""
    _validate_inputs([batch], real_holes, orientations)

    exclusions: List[Exclusion] = []
    if len(real_holes) > len(batch.holes):
        exclusions.append(
            Exclusion(
                orientation_name="*",
                reason=REASON_NO_INJECTIVE_ASSIGNMENT,
                detail=(
                    f"{len(real_holes)} real holes but only "
                    f"{len(batch.holes)} labeled holes; injective matching "
                    "is impossible"
                ),
                real_ids=tuple(real.real_id for real in real_holes),
            )
        )
        return _aggregate(batch.batch_id, [], exclusions, real_holes, tol)

    all_solutions: List[MatchSolution] = []
    for orientation in orientations:
        all_solutions.extend(
            _search_orientation(batch, real_holes, orientation, tol, exclusions)
        )
    return _aggregate(
        batch.batch_id, all_solutions, exclusions, real_holes, tol
    )


def match_batches(
    batches: Sequence[ToolingBatch],
    real_holes: Sequence[RealHole],
    orientations: Sequence[Orientation] = DEFAULT_ORIENTATIONS,
    tol: float = 1e-9,
    include_infeasible: bool = False,
) -> List[BatchMatchResult]:
    """Match a plate against every candidate batch.

    By default only feasible batches are returned, in the input order.  Set
    ``include_infeasible=True`` to also receive batches with no solution
    (their ``exclusions`` explain why each orientation failed).
    """
    _validate_inputs(batches, real_holes, orientations)
    results: List[BatchMatchResult] = []
    for batch in batches:
        result = match_batch(batch, real_holes, orientations, tol)
        if result.feasible or include_infeasible:
            results.append(result)
    return results
