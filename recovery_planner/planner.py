"""Recovery read-plan search.

Search model
------------
* The universe is the <= 12 candidate blocks that can actually be read: their
  disks are online and the per-round capacity is at least one block/disk.
* A *round batch* is any subset of those blocks satisfying the per-round
  resources: for every controller the number of distinct disks touched is at
  most ``controller_disk_limit[controller]``, and for every disk the number
  of blocks read is at most ``disk_block_limit[disk]``.
* Read blocks persist across rounds, so a plan prefix is just a bitmask of
  blocks read so far.  Every edge adds one feasible, disjoint batch and costs
  one round plus the batch bytes; bytes of a mask are fixed by the mask.
* ``min_rounds[mask]`` is the shortest number of feasible batches whose union
  is exactly ``mask`` (a DAG DP over masks because every transition sets new
  bits and therefore moves to a larger integer mask).
* A mask is a goal when every target expression lies in the GF(2) span of its
  block equations.  The optimal plan is the goal mask minimizing
  ``(min_rounds[mask], total_bytes[mask], mask)`` -- rounds first, bytes
  second, mask id only for deterministic ties.

This lexicographic rule is exactly what lets a plan that reads a few more
blocks but spreads them across an uncontended controller win over a cheaper
recovery group whose blocks are all crowded onto one controller and would
need several rounds.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

from .gf2 import combination_over_rows, dot, nullspace_witness
from .model import (
    AmbiguousOriginals,
    Block,
    ExcludedBlock,
    PlanRequest,
    PlanResult,
    PlanningInputError,
    Recombination,
    RoundPlan,
    Target,
)

REASON_DISK_LOST = "disk_lost"
REASON_ZERO_CAPACITY = "zero_round_capacity"


def _bit_indices(mask: int) -> list[int]:
    indices: list[int] = []
    while mask:
        low = mask & -mask
        indices.append(low.bit_length() - 1)
        mask ^= low
    return indices


def _infer_width(blocks: Sequence[Block], targets: Sequence[Target]) -> int:
    width = 1
    for block in blocks:
        width = max(width, block.equation.bit_length())
    for target in targets:
        width = max(width, target.expression.bit_length())
    return width


def _validate_and_normalize(
    request: PlanRequest,
) -> tuple[
    tuple[str, ...],
    tuple[str, ...],
    dict[str, str],
    dict[str, int],
    dict[str, int],
    dict[str, bool],
    int,
]:
    if not isinstance(request, PlanRequest):
        raise PlanningInputError("plan_recovery expects a PlanRequest")
    blocks = tuple(request.blocks)
    targets = tuple(request.targets)
    if not blocks:
        raise PlanningInputError("PlanRequest.blocks must contain at least one candidate")
    if not targets:
        raise PlanningInputError("PlanRequest.targets must contain at least one target")

    block_ids = [b.id for b in blocks]
    if len(set(block_ids)) != len(block_ids):
        raise PlanningInputError(f"duplicate block ids are not allowed: {block_ids}")
    target_ids = [t.id for t in targets]
    if len(set(target_ids)) != len(target_ids):
        raise PlanningInputError(f"duplicate target ids are not allowed: {target_ids}")

    if len(blocks) > request.max_candidate_blocks:
        raise PlanningInputError(
            f"candidate block count {len(blocks)} exceeds the spec bound "
            f"max_candidate_blocks={request.max_candidate_blocks}"
        )
    if request.max_candidate_blocks < 1:
        raise PlanningInputError("max_candidate_blocks must be >= 1")

    controller_of_disk: dict[str, str] = dict(request.disk_controller)
    controller_limits: dict[str, int] = dict(request.controller_disk_limit)
    disk_limits: dict[str, int] = dict(request.disk_block_limit)
    online_map: dict[str, bool] = {d: bool(v) for d, v in (request.disk_online or {}).items()}

    for block in blocks:
        if block.disk not in controller_of_disk:
            raise PlanningInputError(
                f"block {block.id!r} references disk {block.disk!r} without a "
                "disk_controller ownership entry"
            )
        controller = controller_of_disk[block.disk]
        if controller not in controller_limits:
            raise PlanningInputError(
                f"controller {controller!r} of disk {block.disk!r} "
                "is missing from controller_disk_limit"
            )
        if block.disk not in disk_limits:
            raise PlanningInputError(
                f"disk {block.disk!r} is missing from disk_block_limit"
            )

    for controller, limit in controller_limits.items():
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise PlanningInputError(
                f"controller_disk_limit[{controller!r}] must be a non-negative int"
            )
    for disk, limit in disk_limits.items():
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise PlanningInputError(
                f"disk_block_limit[{disk!r}] must be a non-negative int"
            )

    width = _infer_width(blocks, targets)
    if request.symbol_names is not None:
        names = tuple(str(name) for name in request.symbol_names)
        if len(names) != width:
            raise PlanningInputError(
                f"symbol_names has {len(names)} entries but equation masks "
                f"span {width} original segments"
            )
    else:
        names = tuple(f"x{i}" for i in range(width))

    for block in blocks:
        if block.equation >= (1 << width):
            raise PlanningInputError(
                f"block {block.id!r} equation uses a symbol index outside 0..{width - 1}"
            )
    for target in targets:
        if target.expression >= (1 << width):
            raise PlanningInputError(
                f"target {target.id!r} expression uses a symbol index outside 0..{width - 1}"
            )

    return (
        names,
        target_ids,
        controller_of_disk,
        controller_limits,
        disk_limits,
        online_map,
        width,
    )


def _batch_is_feasible(
    batch_mask: int,
    blocks: Sequence[Block],
    controller_of_disk: Mapping[str, str],
    controller_limits: Mapping[str, int],
    disk_limits: Mapping[str, int],
) -> bool:
    """Check one round batch against controller-disk and disk-block caps."""
    blocks_per_disk: Counter[str] = Counter()
    disks_per_controller: dict[str, set[str]] = {}

    for index in _bit_indices(batch_mask):
        block = blocks[index]
        blocks_per_disk[block.disk] += 1
        controller = controller_of_disk[block.disk]
        disks_per_controller.setdefault(controller, set()).add(block.disk)

    for disk, count in blocks_per_disk.items():
        if count > disk_limits[disk]:
            return False
    for controller, disks in disks_per_controller.items():
        if len(disks) > controller_limits[controller]:
            return False
    return True


def _covers_all_targets(
    mask: int,
    usable: Sequence[Block],
    targets: Sequence[Target],
) -> bool:
    rows = [usable[i].equation for i in _bit_indices(mask)]
    return all(combination_over_rows(target.expression, rows) is not None for target in targets)


def plan_recovery(request: PlanRequest) -> PlanResult:
    """Compute the lexicographically optimal recovery read plan.

    See the module docstring for the search model and objective ordering.
    The returned :class:`PlanResult` is fully JSON-serializable via
    :meth:`PlanResult.to_dict`.
    """
    (
        symbol_names,
        _target_ids,
        controller_of_disk,
        controller_limits,
        disk_limits,
        online_map,
        width,
    ) = _validate_and_normalize(request)

    all_blocks = tuple(request.blocks)
    targets = tuple(request.targets)

    # Classify candidates: excluded (lost disk / zero capacity) vs usable.
    excluded: list[ExcludedBlock] = []
    usable: list[Block] = []
    for block in all_blocks:
        controller = controller_of_disk[block.disk]
        online = online_map.get(block.disk, True)
        if not online:
            excluded.append(
                ExcludedBlock(block.id, block.disk, controller, REASON_DISK_LOST)
            )
            continue
        if disk_limits[block.disk] < 1 or controller_limits[controller] < 1:
            excluded.append(
                ExcludedBlock(block.id, block.disk, controller, REASON_ZERO_CAPACITY)
            )
            continue
        usable.append(block)

    candidate_count = len(all_blocks)
    eligible_count = len(usable)

    # A zero target combination is trivially available without reading any
    # block. If every target is zero the optimal plan is the empty plan
    # (0 rounds, 0 bytes), regardless of disk availability.
    if all(target.expression == 0 for target in targets):
        return _zero_target_result(
            targets=targets,
            excluded=tuple(excluded),
            symbol_names=symbol_names,
            candidate_count=candidate_count,
            eligible_count=eligible_count,
        )

    if not usable:
        return _unrecoverable_result(
            targets=targets,
            usable=usable,
            excluded=tuple(excluded),
            symbol_names=symbol_names,
            candidate_count=candidate_count,
            eligible_count=eligible_count,
            width=width,
            note="no candidate block resides on a reachable, capacity-positive disk",
        )

    n = len(usable)
    state_count = 1 << n
    full_mask = state_count - 1

    # Feasibility table and per-mask total bytes.
    feasible = bytearray(state_count)
    mask_bytes = [0] * state_count
    for mask in range(1, state_count):
        low_bit = mask & -mask
        index = low_bit.bit_length() - 1
        mask_bytes[mask] = mask_bytes[mask ^ low_bit] + usable[index].size
        if _batch_is_feasible(
            mask, usable, controller_of_disk, controller_limits, disk_limits
        ):
            feasible[mask] = 1

    # min_rounds[mask] = fewest feasible batches partitioning mask.
    infinity = 10**9
    min_rounds = [infinity] * state_count
    predecessor: list[tuple[int, int] | None] = [None] * state_count
    min_rounds[0] = 0

    for mask in range(state_count):
        rounds_here = min_rounds[mask]
        if rounds_here == infinity:
            continue
        remaining = full_mask ^ mask
        batch = remaining
        while batch:
            if feasible[batch]:
                next_mask = mask | batch  # disjoint -> numerically larger
                candidate_rounds = rounds_here + 1
                if candidate_rounds < min_rounds[next_mask]:
                    min_rounds[next_mask] = candidate_rounds
                    predecessor[next_mask] = (mask, batch)
            batch = (batch - 1) & remaining

    # Choose the goal mask with lexicographically smallest (rounds, bytes).
    # Mask 0 is a goal only when every target expression is zero, which the
    # early trivial path already handles; scanning from 0 keeps the search
    # definition uniform.
    best_mask: int | None = None
    best_key: tuple[int, int, int] | None = None
    for mask in range(state_count):
        if min_rounds[mask] == infinity:
            continue
        if not _covers_all_targets(mask, usable, targets):
            continue
        key = (min_rounds[mask], mask_bytes[mask], mask)
        if best_key is None or key < best_key:
            best_key = key
            best_mask = mask

    if best_mask is None or best_key is None:
        return _unrecoverable_result(
            targets=targets,
            usable=usable,
            excluded=tuple(excluded),
            symbol_names=symbol_names,
            candidate_count=candidate_count,
            eligible_count=eligible_count,
            width=width,
            note="no schedule of usable equations spans every target",
        )

    assert best_key is not None and best_mask is not None
    optimal_rounds, total_bytes, _ = best_key

    # Reconstruct the min-round batch chain.
    batches: list[int] = []
    cursor = best_mask
    while cursor:
        pred = predecessor[cursor]
        if pred is None:  # pragma: no cover - defensive, DP guarantees a path
            raise PlanningInputError(f"internal error: no predecessor for mask {cursor}")
        prev_mask, batch_mask = pred
        batches.append(batch_mask)
        cursor = prev_mask
    batches.reverse()

    selected_indices = _bit_indices(best_mask)
    selected_blocks = tuple(usable[i] for i in selected_indices)
    selected_ids = tuple(block.id for block in selected_blocks)

    # Assemble per-round plans with resource usage and recovery progress.
    round_plans: list[RoundPlan] = []
    cumulative_mask = 0
    recovered: set[str] = set()
    for round_number, batch_mask in enumerate(batches, start=1):
        batch_indices = _bit_indices(batch_mask)
        batch_blocks = [usable[i] for i in batch_indices]
        batch_ids = tuple(block.id for block in batch_blocks)
        round_bytes = sum(block.size for block in batch_blocks)

        disk_counts: Counter[str] = Counter()
        controller_disks: dict[str, set[str]] = {}
        for block in batch_blocks:
            disk_counts[block.disk] += 1
            controller = controller_of_disk[block.disk]
            controller_disks.setdefault(controller, set()).add(block.disk)

        cumulative_mask |= batch_mask
        cumulative_ids = tuple(
            usable[i].id for i in selected_indices if (cumulative_mask >> i) & 1
        )

        newly_recovered: list[str] = []
        cumulative_rows = [usable[i].equation for i in _bit_indices(cumulative_mask)]
        for target in targets:
            if target.id in recovered:
                continue
            if combination_over_rows(target.expression, cumulative_rows) is not None:
                recovered.add(target.id)
                newly_recovered.append(target.id)

        round_plans.append(
            RoundPlan(
                round=round_number,
                block_ids=batch_ids,
                bytes_read=round_bytes,
                controller_disk_starts={
                    controller: len(disks)
                    for controller, disks in sorted(controller_disks.items())
                },
                disk_block_counts={disk: count for disk, count in sorted(disk_counts.items())},
                cumulative_block_ids=cumulative_ids,
                recovered_target_ids=tuple(newly_recovered),
            )
        )

    # Final recombination coefficients over the canonical selected block order.
    selected_rows = [block.equation for block in selected_blocks]
    recombination: dict[str, Recombination] = {}
    for target in targets:
        coeff_mask = combination_over_rows(target.expression, selected_rows)
        if coeff_mask is None:  # pragma: no cover - best_mask is a goal
            raise PlanningInputError(
                f"internal error: target {target.id!r} not spanned by selected plan"
            )
        coefficients = {
            block.id: (coeff_mask >> k) & 1 for k, block in enumerate(selected_blocks)
        }
        used = tuple(block.id for k, block in enumerate(selected_blocks) if (coeff_mask >> k) & 1)
        reconstructed = 0
        for k, block in enumerate(selected_blocks):
            if (coeff_mask >> k) & 1:
                reconstructed ^= block.equation
        recombination[target.id] = Recombination(
            target_id=target.id,
            coefficients=coefficients,
            used_block_ids=used,
            expression_mask=target.expression,
            reconstructed_mask=reconstructed,
            verified=(reconstructed == target.expression),
        )

    return PlanResult(
        recoverable=True,
        rounds=optimal_rounds,
        total_bytes=total_bytes,
        selected_block_ids=selected_ids,
        round_plans=tuple(round_plans),
        recombination=recombination,
        excluded_blocks=tuple(excluded),
        symbol_names=symbol_names,
        objective={"rounds": optimal_rounds, "total_bytes": total_bytes},
        candidate_count=candidate_count,
        eligible_count=eligible_count,
        missing_target_ids=(),
        ambiguous_originals=None,
        diagnostics={
            "search_universe_size": n,
            "feasible_batch_count": sum(feasible),
            "selection_key": {"rounds": optimal_rounds, "total_bytes": total_bytes},
        },
    )


def _zero_target_result(
    *,
    targets: Sequence[Target],
    excluded: tuple[ExcludedBlock, ...],
    symbol_names: tuple[str, ...],
    candidate_count: int,
    eligible_count: int,
) -> PlanResult:
    """Empty plan for requests whose targets are all the zero combination."""
    recombination = {
        target.id: Recombination(
            target_id=target.id,
            coefficients={},
            used_block_ids=(),
            expression_mask=0,
            reconstructed_mask=0,
            verified=True,
        )
        for target in targets
    }
    return PlanResult(
        recoverable=True,
        rounds=0,
        total_bytes=0,
        selected_block_ids=(),
        round_plans=(),
        recombination=recombination,
        excluded_blocks=excluded,
        symbol_names=symbol_names,
        objective={"rounds": 0, "total_bytes": 0},
        candidate_count=candidate_count,
        eligible_count=eligible_count,
        missing_target_ids=(),
        ambiguous_originals=None,
        diagnostics={"reason": "all target expressions are zero; no reads required"},
    )


def _unrecoverable_result(
    *,
    targets: Sequence[Target],
    usable: Sequence[Block],
    excluded: tuple[ExcludedBlock, ...],
    symbol_names: tuple[str, ...],
    candidate_count: int,
    eligible_count: int,
    width: int,
    note: str,
) -> PlanResult:
    """Build the failure result plus two equation-indistinguishable originals."""
    all_rows = [block.equation for block in usable]

    missing: list[Target] = []
    for target in targets:
        if combination_over_rows(target.expression, all_rows) is None:
            missing.append(target)

    ambiguous: AmbiguousOriginals | None = None
    witness_by_target: dict[str, int] = {}
    if missing:
        # Even with zero usable equations the augmented system has a solution
        # for any missing target: two arbitrary original assignments are then
        # indistinguishable because no equation is available at all.
        primary = missing[0]
        witness = nullspace_witness(all_rows, primary.expression, width)
        if witness is not None:
            witness_by_target[primary.id] = witness
            equation_checks = tuple(
                {
                    "block_id": block.id,
                    "disk": block.disk,
                    "equation_mask": block.equation,
                    "value_set_a_output": 0,
                    "value_set_b_output": dot(block.equation, witness),
                    "indistinguishable": dot(block.equation, witness) == 0,
                }
                for block in usable
            )
            target_values = {
                target.id: [
                    dot(target.expression, 0),
                    dot(target.expression, witness),
                ]
                for target in targets
            }
            ambiguous = AmbiguousOriginals(
                target_id=primary.id,
                difference_mask=witness,
                symbol_names=symbol_names,
                values_set_a={name: 0 for name in symbol_names},
                values_set_b={
                    name: (witness >> j) & 1 for j, name in enumerate(symbol_names)
                },
                equation_checks=equation_checks,
                target_values=target_values,
                equations_indistinguishable=all(
                    check["indistinguishable"] for check in equation_checks
                ),
            )

    return PlanResult(
        recoverable=False,
        rounds=0,
        total_bytes=0,
        selected_block_ids=(),
        round_plans=(),
        recombination={},
        excluded_blocks=excluded,
        symbol_names=symbol_names,
        objective={"rounds": 0, "total_bytes": 0},
        candidate_count=candidate_count,
        eligible_count=eligible_count,
        missing_target_ids=tuple(target.id for target in missing),
        ambiguous_originals=ambiguous,
        diagnostics={
            "reason": note,
            "witness_difference_masks": {tid: mask for tid, mask in witness_by_target.items()},
            "usable_equation_count": len(usable),
        },
    )
