"""Global review solver.

A legal interpretation is one consistent choice of

* a single shared backlash width ``w`` from the candidate list,
* an initial gap phase ``g0 in [0, w]`` (unless fixed by the caller),
* a concrete starting lens position ``x0`` inside the given range, and
* a photo -> shutter matching that respects every photo's candidate set,
  the one-shutter-one-photo constraint and the scale-bar intervals.

For every legal matching shape the feasible starting positions form one
integer interval (each calibrated photo contributes a shifted interval).
The solver enumerates all such shapes with backtracking and aggregates, per
photo, the union of shutter ids it is assigned to across *all* legal
interpretations.  Nothing is calibrated per frame: the width and the start
range are global constraints solved jointly.
"""

from __future__ import annotations

from typing import Any

from .backlash import recompute_lens_trajectory
from .model import (
    OrderEntry,
    OrderReview,
    PhotoAttribution,
    ReviewInput,
    ReviewResult,
    SolutionSummary,
    ShutterRecord,
)

__all__ = ["review", "time_window_candidates", "shutter_sort_key"]


def shutter_sort_key(shutter: ShutterRecord) -> tuple[float, int, str]:
    """Chronological ordering key for shutter records."""
    return (float(shutter.time), int(shutter.order), shutter.shutter_id)


def time_window_candidates(
    photo_time: float,
    shutters: tuple[ShutterRecord, ...] | list[ShutterRecord],
    window: float,
) -> tuple[str, ...]:
    """Return shutter ids whose timestamp is within ``window`` of ``photo_time``.

    This is an optional upstream helper for deriving the per-photo candidate
    lists from clock-skew / timestamp uncertainty.  The review itself always
    consumes explicit candidate lists.
    """
    if window < 0:
        raise ValueError("window must be >= 0")
    hits = [
        s.shutter_id
        for s in sorted(shutters, key=shutter_sort_key)
        if abs(float(s.time) - float(photo_time)) <= window + 1e-12
    ]
    return tuple(hits)


def review(inp: ReviewInput) -> ReviewResult:
    """Run the full original-image-order review.

    See module docstring for the interpretation semantics.  The input is
    validated while :class:`ReviewInput` is constructed; invalid references
    raise :class:`ReviewError`.
    """
    photos = inp.photos
    shutters = inp.shutters
    photo_ids = [p.photo_id for p in photos]
    shutter_by_id = {s.shutter_id: s for s in shutters}
    chrono_shutters = sorted(shutters, key=shutter_sort_key)
    chrono_rank = {s.shutter_id: i for i, s in enumerate(chrono_shutters)}
    shutter_order_by_id = {s.shutter_id: shutter_sort_key(s) for s in shutters}

    start_lo, start_hi = inp.start_position_range

    possible: dict[str, set[str]] = {pid: set() for pid in photo_ids}
    physics_edges: set[tuple[int, str]] = set()
    witnesses: list[SolutionSummary] = []
    diagnostics: list[str] = []

    shape_count = 0
    interpretation_count = 0
    order_compatible_any = False
    feasible_widths: set[int] = set()

    best_key: tuple[Any, ...] | None = None
    best_params: tuple[int, int, tuple[str, ...], int] | None = None

    # Per-(width, gap-phase) precomputation.
    for width in inp.gap_candidates:
        if inp.initial_gap is None:
            gap_values = tuple(range(0, width + 1))
        elif inp.initial_gap <= width:
            # A fixed phase is only mechanically possible for widths that can
            # contain it; narrower candidates are simply incompatible.
            gap_values = (inp.initial_gap,)
        else:
            continue

        for gap0 in gap_values:
            # Start at coordinate 0: shutter lens positions are displacements
            # relative to the roll start; the absolute position adds x0.
            disp_traj = recompute_lens_trajectory(
                inp.steps, width, 0, gap0, shutters
            )
            displacement = {
                state.shutter_id: state.lens_position
                for state in disp_traj.shutter_states
            }

            # edge_interval[pi][sid] = inclusive x0 interval making this
            # photo->shutter edge satisfy its scale bar and the start range.
            edge_interval: dict[tuple[int, str], tuple[int, int]] = {}
            reduced_candidates: list[list[str]] = []
            for pi, photo in enumerate(photos):
                kept: list[str] = []
                for sid in photo.candidate_shutters:
                    y = displacement[sid]
                    if photo.scale_interval is None:
                        lo_x0, hi_x0 = start_lo, start_hi
                    else:
                        scale_lo, scale_hi = photo.scale_interval
                        lo_x0 = max(start_lo, scale_lo - y)
                        hi_x0 = min(start_hi, scale_hi - y)
                    if lo_x0 <= hi_x0:
                        edge_interval[(pi, sid)] = (lo_x0, hi_x0)
                        physics_edges.add((pi, sid))
                        kept.append(sid)
                reduced_candidates.append(kept)

            assignment: list[str | None] = [None] * len(photos)
            used_shutters: set[str] = set()

            def dfs(pi: int, joint_lo: int, joint_hi: int, last_rank: int) -> None:
                nonlocal shape_count, interpretation_count, order_compatible_any
                nonlocal best_key, best_params
                if pi == len(photos):
                    if inp.cover_all_shutters and used_shutters != set(
                        shutter_by_id
                    ):
                        return
                    assign_tuple = tuple(assignment)  # type: ignore[arg-type]
                    shape_count += 1
                    interpretation_count += joint_hi - joint_lo + 1
                    feasible_widths.add(width)

                    ranks = [chrono_rank[sid] for sid in assign_tuple]
                    if all(ranks[i] < ranks[i + 1] for i in range(len(ranks) - 1)):
                        order_compatible_any = True

                    for pid, sid in zip(photo_ids, assign_tuple):
                        possible[pid].add(sid)

                    key = (
                        width,
                        gap0,
                        tuple(ranks),
                        joint_lo,
                    )
                    if best_key is None or key < best_key:
                        best_key = key
                        best_params = (width, gap0, assign_tuple, joint_lo)

                    if len(witnesses) < inp.witness_limit:
                        witnesses.append(
                            SolutionSummary(
                                width=width,
                                initial_gap=gap0,
                                assignment=assign_tuple,
                                start_low=joint_lo,
                                start_high=joint_hi,
                            )
                        )
                    return

                for sid in reduced_candidates[pi]:
                    if inp.unique_shutter_per_photo and sid in used_shutters:
                        continue
                    rank = chrono_rank[sid]
                    if inp.enforce_input_order and rank < last_rank:
                        continue
                    edge_lo, edge_hi = edge_interval[(pi, sid)]
                    next_lo = max(joint_lo, edge_lo)
                    next_hi = min(joint_hi, edge_hi)
                    if next_lo > next_hi:
                        continue
                    assignment[pi] = sid
                    used_shutters.add(sid)
                    try:
                        dfs(pi + 1, next_lo, next_hi, rank)
                    finally:
                        used_shutters.discard(sid)
                        assignment[pi] = None

            dfs(0, start_lo, start_hi, last_rank=-1)

    feasible = shape_count > 0

    # ---- Diagnostics for infeasible inputs ---------------------------------
    if not feasible:
        for pi, photo in enumerate(photos):
            if len(photo.candidate_shutters) == 0:
                diagnostics.append(
                    f"photo {photo.photo_id}: no candidate shutter records"
                )
            elif not any((pi, sid) in physics_edges for sid in photo.candidate_shutters):
                reason = (
                    "scale interval and start-position range exclude every "
                    "candidate shutter under every shared width/phase"
                    if photo.scale_interval is not None
                    else "no candidate shutter is compatible"
                )
                diagnostics.append(
                    f"photo {photo.photo_id}: {reason}"
                )
        if not diagnostics:
            if inp.unique_shutter_per_photo:
                diagnostics.append(
                    "candidate sets admit no globally consistent one-to-one "
                    "photo->shutter matching with the scale constraints"
                )
            else:
                diagnostics.append(
                    "candidate sets admit no globally consistent matching "
                    "with the scale constraints"
                )
        if inp.cover_all_shutters:
            diagnostics.append("cover_all_shutters requires every shutter to be used")

    # ---- Canonical trajectory + order review --------------------------------
    canonical_trajectory = None
    order_review: OrderReview | None = None
    canonical_assignment: tuple[str, ...] | None = None
    if best_params is not None:
        canon_w, canon_g0, canonical_assignment, canon_x0 = best_params
        canonical_trajectory = recompute_lens_trajectory(
            inp.steps, canon_w, canon_x0, canon_g0, shutters
        )
        state_by_shutter = {
            state.shutter_id: state for state in canonical_trajectory.shutter_states
        }
        entries = [
            OrderEntry(
                photo_id=photo_ids[i],
                shutter_id=sid,
                shutter_time=shutter_by_id[sid].time,
                lens_position=state_by_shutter[sid].lens_position,
            )
            for i, sid in enumerate(canonical_assignment)
        ]
        canonical_sequence = tuple(
            sorted(entries, key=lambda e: shutter_order_by_id[e.shutter_id])
        )
        ranks_in_input = [
            chrono_rank[sid] for sid in canonical_assignment
        ]
        matches_canonical = all(
            ranks_in_input[i] < ranks_in_input[i + 1]
            for i in range(len(ranks_in_input) - 1)
        )
        inversions = tuple(
            (photo_ids[i], photo_ids[j])
            for i in range(len(photos))
            for j in range(i + 1, len(photos))
            if ranks_in_input[i] > ranks_in_input[j]
        )
        order_review = OrderReview(
            canonical_sequence=canonical_sequence,
            input_photo_order=tuple(photo_ids),
            input_order_matches_canonical=matches_canonical,
            input_order_compatible_with_any_legal=order_compatible_any,
            inversions=inversions,
        )

    # ---- Per-photo attributions --------------------------------------------
    possible_map: dict[str, tuple[str, ...]] = {}
    attributions: list[PhotoAttribution] = []
    for pi, photo in enumerate(photos):
        poss = tuple(
            shutter.shutter_id
            for shutter in chrono_shutters
            if shutter.shutter_id in possible[photo.photo_id]
        )
        possible_map[photo.photo_id] = poss
        reasons: dict[str, str] = {}
        for sid in photo.candidate_shutters:
            if sid in possible[photo.photo_id]:
                continue
            if (pi, sid) not in physics_edges:
                reasons[sid] = (
                    "ruled out by the scale-bar focal interval and the shared "
                    "start-position range for every candidate width and gap phase"
                )
            else:
                reasons[sid] = (
                    "compatible with the local trajectory but never part of a "
                    "complete legal whole-roll matching (shutter uniqueness or "
                    "joint scale/start interval conflict)"
                )
        attr_trajectory = canonical_trajectory if len(poss) == 1 else None
        attributions.append(
            PhotoAttribution(
                photo_id=photo.photo_id,
                candidate_shutters=tuple(photo.candidate_shutters),
                possible_shutters=poss,
                unique=(len(poss) == 1),
                scale_interval=photo.scale_interval,
                trajectory=attr_trajectory,
                elimination_reasons=reasons,
            )
        )

    return ReviewResult(
        feasible=feasible,
        attributions=tuple(attributions),
        possible_map=possible_map,
        feasible_widths=tuple(sorted(feasible_widths)),
        solutions=tuple(witnesses),
        solution_shape_count=shape_count,
        interpretation_count=interpretation_count,
        canonical_trajectory=canonical_trajectory,
        order_review=order_review,
        diagnostics=tuple(diagnostics),
    )
