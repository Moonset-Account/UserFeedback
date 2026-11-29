"""Exact read-order planner for two-layer archive media.

Model
-----
* A *visit* reads every still-needed block that lives on one physical track.
  Reading more sectors of a track the head is already on is free, and a block
  requested by several requests is read once and satisfies all of them.
* Between visits the head pays a seek: ``track_seek_cost`` per physical track
  travelled, plus a flat ``layer_switch_cost`` whenever the visit changes
  layer. These two components are charged separately.
* Crossing into a layer starts the seek from a layer-dependent origin, which
  is what makes same-direction and opposite-direction layers differ (see
  :class:`block_planner.model.DriveGeometry`).

Solution
--------
A visit sequence is a path through the distinct physical tracks holding the
requested blocks. Because a move's cost depends only on the ordered pair of
tracks, a Held-Karp dynamic program over subsets of tracks, keyed by the last
visited track, finds the global optimum exactly. With at most
``MAX_INDEPENDENT_BLOCKS`` distinct blocks there are at most that many tracks,
so the state space is ``n * 2**n`` (n <= 15).

Tie-breaking is deterministic: equal-cost transitions keep the predecessor
with the smaller track index, and the final state likewise prefers the smaller
track index.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .model import (
    OPPOSITE_DIRECTION,
    DriveGeometry,
    DriveMap,
    PlanError,
    ReadRequest,
    RequirementError,
    required_blocks,
    validate_requests,
)

MAX_INDEPENDENT_BLOCKS = 15
_INF = float("inf")


@dataclass(frozen=True)
class HeadState:
    """Head position before the first read.

    ``physical_track=None`` means the position is unknown; the first visit is
    then not charged a seek (there is nothing to seek from). A known physical
    track lets the planner price the initial seek, including a layer change.
    """

    physical_track: Optional[int] = None

    def __post_init__(self) -> None:
        track = self.physical_track
        if track is None:
            return
        if not isinstance(track, int) or isinstance(track, bool):
            raise PlanError("head physical_track must be an int or None")
        if track < 0:
            raise PlanError("head physical_track must be >= 0")

    def validate_for(self, geometry: DriveGeometry) -> None:
        track = self.physical_track
        if track is not None and track >= geometry.total_tracks:
            raise PlanError(
                "head track %d outside media 0..%d"
                % (track, geometry.total_tracks - 1)
            )


@dataclass(frozen=True)
class MoveCost:
    """Cost breakdown of a single head move.

    ``seek_cost`` covers radial travel, ``switch_cost`` covers the layer
    change; they are charged separately and summed into ``total``.
    """

    from_track: Optional[int]
    from_layer: Optional[int]
    to_track: int
    to_layer: int
    layer_changed: bool
    seek_origin: Optional[int]
    distance: int
    seek_cost: int
    switch_cost: int
    total: int


class CostModel:
    """Cost arithmetic for one drive geometry.

    Kept separate from the optimizer so route costs can be checked move by
    move, independently of how the route was found.
    """

    def __init__(self, geometry: DriveGeometry) -> None:
        self.geometry = geometry

    def move(self, from_track: Optional[int], to_track: int) -> MoveCost:
        geo = self.geometry
        if not isinstance(to_track, int) or isinstance(to_track, bool):
            raise PlanError("target track must be an int")
        if to_track < 0 or to_track >= geo.total_tracks:
            raise PlanError("target track %d outside media" % to_track)
        to_layer = geo.layer_of_track(to_track)

        if from_track is None:
            return MoveCost(
                from_track=None,
                from_layer=None,
                to_track=to_track,
                to_layer=to_layer,
                layer_changed=False,
                seek_origin=None,
                distance=0,
                seek_cost=0,
                switch_cost=0,
                total=0,
            )

        if not isinstance(from_track, int) or isinstance(from_track, bool):
            raise PlanError("source track must be an int")
        if from_track < 0 or from_track >= geo.total_tracks:
            raise PlanError("source track %d outside media" % from_track)
        from_layer = geo.layer_of_track(from_track)

        if from_layer == to_layer:
            origin = from_track
            switch = 0
            changed = False
        else:
            changed = True
            switch = geo.layer_switch_cost
            if geo.layer_direction[to_layer] == OPPOSITE_DIRECTION:
                # Opposite-direction layer: the head re-enters at the band edge.
                origin = geo.band_start(to_layer)
            else:
                # Same-direction layer: radial phase is preserved, so the seek
                # starts from the optically aligned track.
                origin = geo.band_start(to_layer) + (from_track - geo.band_start(from_layer))
        distance = abs(to_track - origin)
        seek = distance * geo.track_seek_cost
        return MoveCost(
            from_track=from_track,
            from_layer=from_layer,
            to_track=to_track,
            to_layer=to_layer,
            layer_changed=changed,
            seek_origin=origin,
            distance=distance,
            seek_cost=seek,
            switch_cost=switch,
            total=switch + seek,
        )


@dataclass(frozen=True)
class ReadStep:
    """One physical-track visit. ``order`` is 1-based."""

    order: int
    track: int
    layer: int
    sectors: Tuple[int, ...]
    blocks: Tuple[int, ...]
    move: MoveCost
    cost: int
    cumulative_cost: int
    completes: Tuple[str, ...]
    request_ready_at: Dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Schedule:
    steps: Tuple[ReadStep, ...]
    first_ready_at: Dict[str, int]
    all_ready_at: int
    total_cost: int
    independent_blocks: Tuple[int, ...]
    tracks: Tuple[int, ...]

    def request_ready(self, request_id: str) -> int:
        return self.first_ready_at[request_id]

    def summary(self) -> str:
        lines = [
            "total %d ticks over %d visit(s) for %d block(s)"
            % (self.total_cost, len(self.steps), len(self.independent_blocks))
        ]
        for step in self.steps:
            move = step.move
            if move.from_track is None:
                origin = "head-unknown"
            else:
                origin = "L%d:%d" % (move.from_layer, move.from_track)
            lines.append(
                "  #%d L%d track %-2d sectors %-8s blocks %-10s from %-9s "
                "seek_origin=%s d=%-2d switch=%d seek=%d total=%d cum=%d"
                % (
                    step.order,
                    step.layer,
                    step.track,
                    str(step.sectors),
                    str(step.blocks),
                    origin,
                    "-" if move.seek_origin is None else move.seek_origin,
                    move.distance,
                    move.switch_cost,
                    move.seek_cost,
                    step.cost,
                    step.cumulative_cost,
                )
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class Plan:
    schedule: Schedule
    head: HeadState
    exact: bool
    cost_model: CostModel
    notes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class _TrackOption:
    track: int
    layer: int
    blocks: Tuple[int, ...]
    sectors: Tuple[int, ...]


def _require_int(value: object, name: str, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise PlanError("%s must be an int >= %d" % (name, minimum))
    return value


def _build_options(
    drive_map: DriveMap, requests: Sequence[ReadRequest]
) -> Tuple[Tuple[_TrackOption, ...], Tuple[int, ...]]:
    geometry = drive_map.geometry
    blocks = required_blocks(requests)
    blocks_by_track: Dict[int, List[Tuple[int, int]]] = {}
    for block in blocks:
        track, sector = drive_map.resolve_block(block)
        blocks_by_track.setdefault(track, []).append((block, sector))
    options = tuple(
        _TrackOption(
            track=track,
            layer=geometry.layer_of_track(track),
            blocks=tuple(sorted(block for block, _ in entries)),
            sectors=tuple(sorted(sector for _, sector in entries)),
        )
        for track, entries in sorted(blocks_by_track.items())
    )
    return options, blocks


def plan_reads(
    drive_map: DriveMap,
    head: HeadState,
    requests: Sequence[ReadRequest],
    max_independent_blocks: int = MAX_INDEPENDENT_BLOCKS,
) -> Plan:
    """Compute the minimum-cost legal read order for ``requests``.

    Parameters
    ----------
    drive_map:
        Geometry, zone layout and bad-zone remaps.
    head:
        Initial head position (unknown, or a physical track number).
    requests:
        Read requests. Blocks are physical sectors, so a block shared by two
        requests is read once.
    max_independent_blocks:
        Safety cap on distinct requested blocks (1..15).

    Returns
    -------
    Plan
        ``plan.schedule.steps`` is the ordered route with per-step cost
        breakdowns and cumulative time; ``plan.schedule.first_ready_at`` maps
        request id to the tick at which its final block became available.
    """
    _require_int(max_independent_blocks, "max_independent_blocks", 1)
    if max_independent_blocks > MAX_INDEPENDENT_BLOCKS:
        raise PlanError("max_independent_blocks must be <= %d" % MAX_INDEPENDENT_BLOCKS)
    geometry = drive_map.geometry
    head.validate_for(geometry)
    validate_requests(requests, geometry)

    options, blocks = _build_options(drive_map, requests)
    if len(blocks) > max_independent_blocks:
        raise RequirementError(
            "plan needs %d independent blocks, cap is %d"
            % (len(blocks), max_independent_blocks)
        )
    if not options:
        raise RequirementError("no requested blocks")

    cost_model = CostModel(geometry)
    n = len(options)
    head_moves = [cost_model.move(head.physical_track, opt.track) for opt in options]
    move_costs = [
        [0 if i == j else cost_model.move(options[i].track, options[j].track).total for j in range(n)]
        for i in range(n)
    ]
    sequence = _held_karp(n, [m.total for m in head_moves], move_costs)
    schedule = _build_schedule(
        drive_map, head, requests, options, head_moves, sequence, cost_model
    )
    return Plan(
        schedule=schedule,
        head=head,
        exact=True,
        cost_model=cost_model,
        notes=(),
    )


def _held_karp(n: int, head_costs: Sequence[int], move_costs: Sequence[Sequence[int]]) -> List[int]:
    """Return an optimal track visit order as indices into the options."""
    if n == 1:
        return [0]
    full = 1 << n
    dp: List[List[float]] = [[_INF] * n for _ in range(full)]
    parent: List[List[int]] = [[-1] * n for _ in range(full)]
    for j in range(n):
        dp[1 << j][j] = head_costs[j]

    for mask in range(full):
        row = dp[mask]
        rest = (full - 1) ^ mask
        for last in range(n):
            if not (mask >> last) & 1:
                continue
            base = row[last]
            if base == _INF:
                continue
            costs = move_costs[last]
            candidates = rest
            while candidates:
                low = candidates & -candidates
                nxt = low.bit_length() - 1
                cand = base + costs[nxt]
                target_row = dp[mask | low]
                current = target_row[nxt]
                if cand < current or (cand == current and last < parent[mask | low][nxt]):
                    target_row[nxt] = cand
                    parent[mask | low][nxt] = last
                candidates ^= low

    best_last = -1
    best_cost = _INF
    final_row = dp[full - 1]
    for last in range(n):
        value = final_row[last]
        if value < best_cost or (value == best_cost and last < best_last):
            best_cost = value
            best_last = last
    if best_last < 0:  # pragma: no cover
        raise PlanError("no feasible read order")

    order: List[int] = []
    mask = full - 1
    last = best_last
    while last >= 0:
        order.append(last)
        prev = parent[mask][last]
        mask ^= 1 << last
        last = prev
    order.reverse()
    return order


def _build_schedule(
    drive_map: DriveMap,
    head: HeadState,
    requests: Sequence[ReadRequest],
    options: Sequence[_TrackOption],
    head_moves: Sequence[MoveCost],
    sequence: Sequence[int],
    cost_model: CostModel,
) -> Schedule:
    geometry = drive_map.geometry
    cumulative = 0
    previous: Optional[int] = None
    steps: List[ReadStep] = []
    read_so_far: set = set()
    first_ready: Dict[str, int] = {}

    for order, idx in enumerate(sequence, start=1):
        option = options[idx]
        this_move = head_moves[idx] if previous is None else cost_model.move(
            options[previous].track, option.track
        )
        cumulative += this_move.total
        read_so_far.update(option.blocks)
        completes = tuple(
            request.request_id
            for request in requests
            if request.request_id not in first_ready
            and all(block in read_so_far for block in request.blocks)
        )
        for request_id in completes:
            first_ready[request_id] = cumulative
        steps.append(
            ReadStep(
                order=order,
                track=option.track,
                layer=option.layer,
                sectors=option.sectors,
                blocks=option.blocks,
                move=this_move,
                cost=this_move.total,
                cumulative_cost=cumulative,
                completes=completes,
                request_ready_at=dict(first_ready),
            )
        )
        previous = idx

    all_blocks = {b for opt in options for b in opt.blocks}
    if read_so_far != all_blocks:  # pragma: no cover
        raise PlanError("schedule did not read every block")
    missing = [r.request_id for r in requests if r.request_id not in first_ready]
    if missing:  # pragma: no cover
        raise PlanError("requests never completed: %r" % (missing,))

    return Schedule(
        steps=tuple(steps),
        first_ready_at=dict(first_ready),
        all_ready_at=cumulative,
        total_cost=cumulative,
        independent_blocks=tuple(sorted(all_blocks)),
        tracks=tuple(options[i].track for i in sequence),
    )


def plan_for_order(
    drive_map: DriveMap,
    head: HeadState,
    requests: Sequence[ReadRequest],
    track_order: Sequence[int],
) -> Schedule:
    """Price an explicitly supplied route.

    ``track_order`` must list exactly the physical tracks that hold needed
    blocks, each once. This is the audit path: it performs no optimisation and
    lets a caller or a test recompute the route cost from the stated rules.
    """
    geometry = drive_map.geometry
    head.validate_for(geometry)
    validate_requests(requests, geometry)
    options, _ = _build_options(drive_map, requests)
    by_track = {opt.track: opt for opt in options}
    order = list(track_order)
    if len(set(order)) != len(order):
        raise PlanError("track_order repeats a track")
    if set(order) != set(by_track):
        raise PlanError(
            "track_order must visit exactly the tracks holding blocks: %s"
            % sorted(by_track)
        )
    cost_model = CostModel(geometry)
    head_moves = [cost_model.move(head.physical_track, opt.track) for opt in options]
    sequence = [options.index(by_track[track]) for track in order]
    return _build_schedule(
        drive_map, head, requests, options, head_moves, sequence, cost_model
    )


def verify_schedule(plan: Plan, drive_map: DriveMap, requests: Sequence[ReadRequest]) -> None:
    """Recompute a plan from scratch and assert every accounting detail.

    Raises ``AssertionError`` on any mismatch. Uses only the public cost rules,
    so it audits the optimizer rather than trusting it.
    """
    validate_requests(requests, drive_map.geometry)
    geometry = drive_map.geometry
    cost_model = CostModel(geometry)
    schedule = plan.schedule
    required = set(required_blocks(requests))

    covered: set = set()
    cumulative = 0
    previous_track = plan.head.physical_track
    for step in schedule.steps:
        expected_move = cost_model.move(previous_track, step.track)
        assert expected_move == step.move, "move mismatch at step %d" % step.order
        assert expected_move.seek_cost + expected_move.switch_cost == expected_move.total
        cumulative += expected_move.total
        assert cumulative == step.cumulative_cost, "cumulative mismatch at step %d" % step.order
        assert step.layer == geometry.layer_of_track(step.track)
        for block in step.blocks:
            assert block in required, "step %d reads unrequested block %d" % (step.order, block)
            track, sector = drive_map.resolve_block(block)
            assert track == step.track, "block %d not on visited track %d" % (block, step.track)
            assert sector in step.sectors, "sector record missing for block %d" % block
        duplicate = covered.intersection(step.blocks)
        assert not duplicate, "block(s) %s read twice" % sorted(duplicate)
        covered.update(step.blocks)
        previous_track = step.track

    assert covered == required, "schedule covers %d of %d blocks" % (len(covered), len(required))
    assert schedule.total_cost == cumulative, "total cost mismatch"
    assert schedule.all_ready_at == cumulative

    seen: set = set()
    verified: set = set()
    for step in schedule.steps:
        seen.update(step.blocks)
        for request in requests:
            rid = request.request_id
            if rid in verified:
                continue
            if all(block in seen for block in request.blocks):
                assert schedule.first_ready_at[rid] == step.cumulative_cost, (
                    "request %r readiness mismatch" % rid
                )
                verified.add(rid)
    for request in requests:
        assert request.request_id in verified, "request %r never ready" % request.request_id
