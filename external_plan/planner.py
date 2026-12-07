"""Optimal merge-tree / execution-order planner.

The search state is a *partition* of the ``n`` initial runs into the segments
currently on disk: a state ``(mask_1, ..., mask_m)`` (canonically sorted)
means each block ``mask_j`` is one live segment whose per-key counts are the
sum of its leaves.

A transition merges ``k`` current blocks (``2 <= k <= fan_in``) into one new
block.  The concrete step accounting is::

    read  = sum(size[selected blocks])
    write = size[union mask]          # RLE bytes of the produced segment
                                      # (final step: final output bytes)

The search itself weights each transition by the variable part of the cost
identity (see ``plan_merges``): ``2 * write`` for a non-final merge and ``0``
for the final merge; the reconstructed plan reports the full read+write.

Disk accounting follows the mandated conservative rule: until the output of an
intermediate merge is complete, every input still occupies temp disk, and the
full output is present at completion, so the step peak is
``live_total_before + output_size``.  The final merge streams its output to the
final destination and writes no temp segment, so its temp peak is only
``live_total_before``.

Every legal plan is a path from the singleton partition to the one-block
partition.  Total bytes decompose into a constant baseline (all initial reads
plus the final output write) and twice the sum of non-root segment sizes; the
search therefore runs Dijkstra on that additive penalty over the partition
graph and stops when the goal is popped, reconstructing the concrete order.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Mapping, Sequence

from .codec import DEFAULT_CODEC, SegmentCodec, validate_keys_homogeneous
from .model import (
    ExecutionPlan,
    InitialRun,
    InfeasiblePlanError,
    MergeStep,
    TreeNode,
    merge_counts,
    run_size,
)

MAX_INITIAL_RUNS = 10


def coerce_runs(runs: Sequence[InitialRun | Mapping[str, Any]]) -> tuple[InitialRun, ...]:
    out: list[InitialRun] = []
    for idx, run in enumerate(runs):
        if isinstance(run, InitialRun):
            out.append(run)
        elif isinstance(run, Mapping):
            counts = run.get("counts")
            if counts is None:
                raise ValueError(f"run #{idx} mapping requires 'counts'")
            rid = run.get("run_id", run.get("id", f"r{idx}"))
            size = run.get("size_bytes")
            out.append(InitialRun(counts=dict(counts), run_id=str(rid), size_bytes=size))
        else:
            raise TypeError(
                "runs must be InitialRun instances or mappings with 'counts'"
            )
    return tuple(out)


@dataclass(frozen=True)
class _SubsetData:
    counts: tuple[dict[Any, int], ...]
    size: tuple[int, ...]


def build_subset_data(
    runs: Sequence[InitialRun], codec: SegmentCodec
) -> _SubsetData:
    """Precompute combined counts and encoded size for every bitmask."""
    n = len(runs)
    total = 1 << n
    counts: list[dict[Any, int] | None] = [None] * total
    size = [0] * total

    for i, run in enumerate(runs):
        mask = 1 << i
        c = run.normalized_counts()
        counts[mask] = dict(c)
        size[mask] = run_size(run, codec)

    counts[0] = {}
    size[0] = 0

    for mask in range(1, total):
        if counts[mask] is not None:
            continue  # singleton already populated
        lsb = mask & -mask
        prev = mask ^ lsb
        i = lsb.bit_length() - 1
        combined = merge_counts(counts[prev], runs[i].normalized_counts())  # type: ignore[arg-type]
        counts[mask] = combined
        size[mask] = codec.encoded_size(combined)

    return _SubsetData(counts=tuple(counts), size=tuple(size))  # type: ignore[arg-type]


def _initial_state(n: int) -> tuple[int, ...]:
    return tuple(1 << i for i in range(n))


def plan_merges(
    runs: Sequence[InitialRun | Mapping[str, Any]],
    fan_in: int,
    temp_peak_bytes: int | None = None,
    codec: SegmentCodec = DEFAULT_CODEC,
    *,
    on_infeasible: str = "raise",
) -> ExecutionPlan | None:
    """Return the minimum-total-bytes feasible merge plan.

    Parameters
    ----------
    runs:
        At most 10 initial runs (``InitialRun`` or ``{"id", "counts",
        "size_bytes"?}`` mappings).
    fan_in:
        Maximum number of segments merged in one step (``>= 2``).
    temp_peak_bytes:
        Maximum allowed simultaneous temp-disk bytes.  ``None`` means unlimited.
    codec:
        Segment encoding used for every produced segment (default
        :class:`VarintRLECodec`).
    on_infeasible:
        ``"raise"`` (default) raises :class:`InfeasiblePlanError`; ``"none"``
        returns ``None``.
    """
    runs_t = coerce_runs(runs)
    n = len(runs_t)
    if not 1 <= n <= MAX_INITIAL_RUNS:
        raise ValueError(f"expected 1..{MAX_INITIAL_RUNS} initial runs, got {n}")
    if not isinstance(fan_in, int) or isinstance(fan_in, bool) or fan_in < 2:
        raise ValueError("fan_in must be an integer >= 2")
    if temp_peak_bytes is not None and (
        not isinstance(temp_peak_bytes, int)
        or isinstance(temp_peak_bytes, bool)
        or temp_peak_bytes < 0
    ):
        raise ValueError("temp_peak_bytes must be a non-negative int or None")

    validate_keys_homogeneous([r.normalized_counts() for r in runs_t])

    peak_limit = math.inf if temp_peak_bytes is None else float(temp_peak_bytes)
    data = build_subset_data(runs_t, codec)
    sz = data.size
    full = (1 << n) - 1
    start = _initial_state(n)
    initial_temp = sum(sz[m] for m in start)

    if initial_temp > peak_limit:
        reason = (
            f"initial runs already occupy {initial_temp} bytes, exceeding "
            f"temp peak {temp_peak_bytes}"
        )
        if on_infeasible == "none":
            return None
        raise InfeasiblePlanError(
            reason,
            diagnostics={"initial_temp_bytes": initial_temp, "fan_in": fan_in},
        )

    if n == 1:
        return _build_single_run_plan(
            runs_t, fan_in, temp_peak_bytes, codec, data, initial_temp
        )

    # Search the partition graph with Dijkstra on the *variable* byte penalty.
    #
    # For any complete plan the total merge I/O has the invariant
    #   total_bytes = initial_total + final_output_size
    #                 + 2 * sum(size of every non-root produced segment)
    # because every leaf is read once and every intermediate segment is
    # written once and read once by its parent, while the root output is
    # written once.  The constant baseline is identical for all plans, so the
    # search only accumulates ``2 * out_size`` for each non-final merge; the
    # final merge contributes zero penalty.  Edge feasibility (disk peak and
    # fan-in) is checked locally, and the first time the goal is popped the
    # path is globally optimal.
    goal: tuple[int, ...] = (full,)
    dist: dict[tuple[int, ...], int] = {start: 0}
    parent: dict[
        tuple[int, ...], tuple[tuple[int, ...], tuple[int, ...]]
    ] = {}
    heap: list[tuple[int, tuple[int, ...]]] = [(0, start)]
    expanded = 0

    while heap:
        penalty, state = heapq.heappop(heap)
        if penalty != dist.get(state):
            continue
        if state == goal:
            break
        expanded += 1
        blocks = state
        m = len(blocks)
        live_total = sum(sz[b] for b in blocks)
        max_k = min(fan_in, m)
        for k in range(2, max_k + 1):
            for idx_combo in combinations(range(m), k):
                chosen = tuple(blocks[i] for i in idx_combo)
                union = 0
                for b in chosen:
                    union |= b
                out_size = sz[union]
                is_final = union == full
                if is_final:
                    step_peak = live_total  # final output streams off temp disk
                    edge_penalty = 0
                else:
                    step_peak = live_total + out_size
                    edge_penalty = 2 * out_size
                if step_peak > peak_limit:
                    continue
                chosen_set = set(idx_combo)
                remaining = [
                    b for i, b in enumerate(blocks) if i not in chosen_set
                ]
                new_state = tuple(sorted(remaining + [union]))
                new_penalty = penalty + edge_penalty
                old = dist.get(new_state)
                if old is None or new_penalty < old:
                    dist[new_state] = new_penalty
                    parent[new_state] = (state, chosen)
                    heapq.heappush(heap, (new_penalty, new_state))

    if goal not in dist:
        reason = (
            f"no merge tree/order with fan_in<={fan_in} fits temp peak "
            f"{temp_peak_bytes} (initial usage {initial_temp} bytes)"
        )
        if on_infeasible == "none":
            return None
        raise InfeasiblePlanError(
            reason,
            diagnostics={
                "initial_temp_bytes": initial_temp,
                "fan_in": fan_in,
                "temp_peak_bytes": temp_peak_bytes,
                "states_expanded": expanded,
            },
        )

    return _reconstruct(
        goal=goal,
        start=start,
        parent=parent,
        runs=runs_t,
        fan_in=fan_in,
        temp_peak_bytes=temp_peak_bytes,
        codec=codec,
        data=data,
        initial_temp=initial_temp,
    )


def _build_single_run_plan(
    runs: Sequence[InitialRun],
    fan_in: int,
    temp_peak_bytes: int | None,
    codec: SegmentCodec,
    data: _SubsetData,
    initial_temp: int,
) -> ExecutionPlan:
    run = runs[0]
    mask = 1
    leaf = TreeNode(
        node_id=f"run:{run.run_id or 'r0'}",
        is_leaf=True,
        leaf_index=0,
        mask=mask,
        size_bytes=data.size[mask],
        counts=dict(data.counts[mask]),
    )
    final_counts = dict(data.counts[mask])
    # No merge is needed: the single sorted run is already the result.  The
    # final emission writes the encoded result once (merge-phase I/O is zero).
    return ExecutionPlan(
        runs=tuple(runs),
        fan_in=fan_in,
        temp_peak_bytes=temp_peak_bytes,
        codec_name=type(codec).__name__,
        steps=(),
        tree=leaf,
        final_counts=final_counts,
        initial_temp_bytes=initial_temp,
        peak_temp_bytes=initial_temp,
        total_read_bytes=0,
        total_write_bytes=data.size[mask],
        total_bytes=data.size[mask],
        trivial_single_run=True,
    )


def _reconstruct(
    *,
    goal: tuple[int, ...],
    start: tuple[int, ...],
    parent: Mapping[
        tuple[int, ...], tuple[tuple[int, ...], tuple[int, ...]]
    ],
    runs: Sequence[InitialRun],
    fan_in: int,
    temp_peak_bytes: int | None,
    codec: SegmentCodec,
    data: _SubsetData,
    initial_temp: int,
) -> ExecutionPlan:
    # Walk predecessor links goal -> start, then reverse to execution order.
    edges_rev: list[tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]] = []
    cur = goal
    while cur != start:
        prev_state, chosen = parent[cur]
        edges_rev.append((prev_state, chosen, cur))
        cur = prev_state
    edges = list(reversed(edges_rev))

    n = len(runs)
    sid_for_mask: dict[int, str] = {}
    node_for_mask: dict[int, TreeNode] = {}
    for i, run in enumerate(runs):
        mask = 1 << i
        sid = f"run:{run.run_id or f'r{i}'}"
        sid_for_mask[mask] = sid
        node_for_mask[mask] = TreeNode(
            node_id=sid,
            is_leaf=True,
            leaf_index=i,
            mask=mask,
            size_bytes=data.size[mask],
            counts=dict(data.counts[mask]),
        )

    steps: list[MergeStep] = []
    full = (1 << n) - 1
    total_read = 0
    total_write = 0
    peak = initial_temp

    for seq, (state_before, chosen, state_after) in enumerate(edges, start=1):
        union = 0
        read_bytes = 0
        input_ids: list[str] = []
        child_nodes: list[TreeNode] = []
        for mask in chosen:
            union |= mask
            read_bytes += data.size[mask]
            input_ids.append(sid_for_mask[mask])
            child_nodes.append(node_for_mask[mask])

        write_bytes = data.size[union]
        is_final = union == full
        live_before = sum(data.size[b] for b in state_before)
        if is_final:
            step_peak = live_before
            kind = "final"
        else:
            step_peak = live_before + write_bytes
            kind = "intermediate"
        space_after = sum(data.size[b] for b in state_after)

        output_id = f"merge:{seq}"
        step = MergeStep(
            seq=seq,
            kind=kind,
            input_ids=tuple(input_ids),
            output_id=output_id,
            output_mask=union,
            read_bytes=read_bytes,
            write_bytes=write_bytes,
            live_before_bytes=live_before,
            temp_peak_bytes=step_peak,
            space_after_bytes=space_after,
            fan_in_used=len(chosen),
        )
        steps.append(step)
        total_read += read_bytes
        total_write += write_bytes
        peak = max(peak, step_peak)

        node_for_mask[union] = TreeNode(
            node_id=output_id,
            is_leaf=False,
            leaf_index=None,
            mask=union,
            size_bytes=write_bytes,
            counts=dict(data.counts[union]),
            children=tuple(child_nodes),
        )
        sid_for_mask[union] = output_id

    root = node_for_mask[full]
    final_counts = dict(data.counts[full])

    return ExecutionPlan(
        runs=tuple(runs),
        fan_in=fan_in,
        temp_peak_bytes=temp_peak_bytes,
        codec_name=type(codec).__name__,
        steps=tuple(steps),
        tree=root,
        final_counts=final_counts,
        initial_temp_bytes=initial_temp,
        peak_temp_bytes=peak,
        total_read_bytes=total_read,
        total_write_bytes=total_write,
        total_bytes=total_read + total_write,
    )
