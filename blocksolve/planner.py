"""Finite-slot recomputation planning.

The scheduling model (documented contract)
------------------------------------------

* Blocks are tasks.  Block ``i`` can be *solved* only when every effective
  dependency ``j in deps[i]`` already has a result in one of the ``K`` work
  slots.
* Solving ``i`` writes its result into a slot, so the transition needs one free
  slot in addition to the dependency slots: before the solve at most ``K-1``
  blocks may be resident (and ``i`` itself must not already be resident).
* A ``release`` action evicts one resident block at zero solve cost.  Released
  results may be solved again later (recomputation), even when the block was
  already delivered to the caller item by item.
* The plan must solve every caller-requested block at least once; all blocks in
  their transitive dependency closure are therefore solved as well.

For small instances :func:`plan_recomputation` runs an exact Dijkstra search on
``(resident_mask, ever_solved_mask)`` states with lexicographic cost
``(number_of_block_solves, number_of_actions)``.  It returns a proven
minimum-solve plan (the secondary key only breaks ties between equal-solve
plans in favour of shorter traces).
"""

from __future__ import annotations

import heapq
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from .errors import PlanSearchLimitError, SlotCapacityError
from .system import BlockSystem, Requests


@dataclass(frozen=True)
class PlanAction:
    """One atomic executor action.

    ``kind`` is ``"solve"`` (one block solve, cost 1) or ``"release"``
    (evict a block result from a slot, cost 0 solves).
    """

    kind: str
    block: int

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "block": self.block}


@dataclass(frozen=True)
class StepTrace:
    """Trace of one block-solve step and its retain/release decision.

    The release burst listed in ``released`` happens immediately *before* the
    solve of ``executed`` (it makes room / drops blocks the step no longer
    needs).  ``retained`` is the slot set right after the solve and equals the
    next step's ``resident_before``.
    """

    step: int
    executed: int
    released: tuple[int, ...]
    resident_before: tuple[int, ...]
    resident_at_execute: tuple[int, ...]
    retained: tuple[int, ...]
    dependencies: tuple[int, ...]
    delivered_blocks: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "executed": self.executed,
            "released": list(self.released),
            "resident_before": list(self.resident_before),
            "resident_at_execute": list(self.resident_at_execute),
            "retained": list(self.retained),
            "dependencies": list(self.dependencies),
            "delivered_blocks": list(self.delivered_blocks),
        }


@dataclass
class RecomputePlan:
    """A slot-aware schedule with its per-step retain/release trace."""

    slots: int
    requested_blocks: tuple[int, ...]
    closure: tuple[int, ...]
    actions: tuple[PlanAction, ...]
    steps: tuple[StepTrace, ...]
    solve_count: int
    release_count: int
    optimal: bool
    method: str
    min_solves: int | None = None
    note: str | None = None

    @property
    def feasible(self) -> bool:
        return True

    def action_dicts(self) -> list[dict[str, Any]]:
        return [a.to_dict() for a in self.actions]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slots": self.slots,
            "requested_blocks": list(self.requested_blocks),
            "closure": list(self.closure),
            "method": self.method,
            "optimal": self.optimal,
            "min_solves": self.min_solves,
            "solve_count": self.solve_count,
            "release_count": self.release_count,
            "note": self.note,
            "actions": self.action_dicts(),
            "steps": [s.to_dict() for s in self.steps],
        }

    def trace_lines(self) -> list[str]:
        """Human-readable per-step trace (used by the CLI and README examples)."""
        lines = [
            f"plan: method={self.method} slots={self.slots} "
            f"solves={self.solve_count}"
            + (f" (optimal={self.min_solves})" if self.min_solves is not None else "")
        ]
        for s in self.steps:
            rel = f"release {list(s.released)}" if s.released else "release []"
            lines.append(
                f"  step {s.step:>2}: solve block {s.executed:<2} "
                f"deps={list(s.dependencies)} | {rel} | "
                f"retain {list(s.retained)}"
                + (f" | output {list(s.delivered_blocks)}" if s.delivered_blocks else "")
            )
        return lines


# --------------------------------------------------------------------------- #
# Shared trace construction
# --------------------------------------------------------------------------- #


def build_steps(
    system: BlockSystem,
    actions: Sequence[PlanAction],
    slots: int,
    requested_blocks: Sequence[int],
) -> tuple[tuple[StepTrace, ...], int, int]:
    """Turn an atomic action sequence into per-solve :class:`StepTrace` objects.

    Also validates the action sequence against the slot contract as it walks it
    (the planners generate legal sequences; the executor re-checks at run time).
    """
    requested = set(requested_blocks)
    resident: set[int] = set()
    ever_solved: set[int] = set()
    steps: list[StepTrace] = []
    release_buffer: list[int] = []
    macro_start: tuple[int, ...] = ()
    solve_count = 0
    release_count = 0

    for action in actions:
        b = action.block
        if action.kind == "release":
            release_count += 1
            if b not in resident:
                raise ValueError(f"trace invalid: release of block {b} not in slots")
            resident.remove(b)
            release_buffer.append(b)
        elif action.kind == "solve":
            solve_count += 1
            deps = tuple(system.deps[b])
            for j in deps:
                if j not in resident:
                    raise ValueError(
                        f"trace invalid: solve block {b} requires dependency {j} "
                        "which is not resident"
                    )
            if b in resident:
                raise ValueError(f"trace invalid: solve block {b} already resident")
            if len(resident) >= slots:
                raise ValueError(
                    f"trace invalid: solve block {b} with {len(resident)} "
                    f"resident and only {slots} slots"
                )
            delivered: tuple[int, ...] = ()
            if b in requested and b not in ever_solved:
                delivered = (b,)
            resident.add(b)
            ever_solved.add(b)
            steps.append(
                StepTrace(
                    step=len(steps) + 1,
                    executed=b,
                    released=tuple(release_buffer),
                    resident_before=macro_start,
                    resident_at_execute=tuple(sorted(resident - {b})),
                    retained=tuple(sorted(resident)),
                    dependencies=deps,
                    delivered_blocks=delivered,
                )
            )
            release_buffer = []
            macro_start = tuple(sorted(resident))
        else:  # pragma: no cover - defensive
            raise ValueError(f"unknown action kind {action.kind!r}")

    if release_buffer:
        raise ValueError("trace invalid: release actions after the final solve are not grouped")
    return tuple(steps), solve_count, release_count


def _prepare(system: BlockSystem, requests: Requests, slots: int) -> tuple[
    tuple[int, ...], tuple[int, ...], int, dict[int, int], int
]:
    if not isinstance(slots, int) or isinstance(slots, bool) or slots < 1:
        raise ValueError(f"slots must be a positive integer, got {slots!r}")
    components = system.parse_requests(requests)
    requested_blocks = tuple(sorted({c.block for c in components}))
    closure = tuple(sorted(system.closure(requested_blocks)))
    idx = {b: k for k, b in enumerate(closure)}
    need = max((len(system.deps[i]) for i in closure), default=0) + 1
    if slots < need:
        tight = max(closure, key=lambda i: len(system.deps[i])) if closure else None
        raise SlotCapacityError(slots, need, tight)
    req_mask = 0
    for b in requested_blocks:
        req_mask |= 1 << idx[b]
    dep_masks: list[int] = []
    for b in closure:
        mask = 0
        for j in system.deps[b]:
            mask |= 1 << idx[j]
        dep_masks.append(mask)
    return requested_blocks, closure, req_mask, idx, len(closure)


def _make_plan(
    system: BlockSystem,
    slots: int,
    requested_blocks: tuple[int, ...],
    closure: tuple[int, ...],
    actions: list[PlanAction] | tuple[PlanAction, ...],
    *,
    optimal: bool,
    method: str,
    min_solves: int | None,
    note: str | None = None,
) -> RecomputePlan:
    steps, solves, releases = build_steps(system, actions, slots, requested_blocks)
    return RecomputePlan(
        slots=slots,
        requested_blocks=requested_blocks,
        closure=closure,
        actions=tuple(actions),
        steps=steps,
        solve_count=solves,
        release_count=releases,
        optimal=optimal,
        method=method,
        min_solves=min_solves,
        note=note,
    )


# --------------------------------------------------------------------------- #
# Exact minimiser (small instances)
# --------------------------------------------------------------------------- #


def plan_recomputation(
    system: BlockSystem,
    requests: Requests = None,
    slots: int = 1,
    *,
    max_states: int = 2_000_000,
) -> RecomputePlan:
    """Find the minimum-block-solve schedule under ``slots`` work slots.

    The search is an exact shortest-path computation over
    ``(resident_mask, ever_solved_mask)`` with edge costs ``(solves, actions)``
    lexicographic.  It returns an :class:`RecomputePlan` whose
    ``solve_count`` is the proven global minimum (``min_solves`` equals it).

    Raises :class:`SlotCapacityError` when even one execution of a required
    block cannot fit, and :class:`PlanSearchLimitError` when the exact state
    budget is exhausted (use :func:`greedy_plan` for large instances).
    """
    requested_blocks, closure, req_mask, idx, m = _prepare(system, requests, slots)
    if not requested_blocks:
        return _make_plan(
            system, slots, requested_blocks, closure, [],
            optimal=True, method="exact-dijkstra", min_solves=0,
            note="no components requested",
        )

    dep_masks = [0] * m
    for k, b in enumerate(closure):
        for j in system.deps[b]:
            dep_masks[k] |= 1 << idx[j]

    start = (0, 0)
    # dist[state] = best (solve_count, action_count)
    dist: dict[tuple[int, int], tuple[int, int]] = {start: (0, 0)}
    parent: dict[tuple[int, int], tuple[tuple[int, int], PlanAction]] = {}
    counter = 0
    heap: list[tuple[int, int, int, int, int]] = [(0, 0, counter, 0, 0)]
    visited = 0
    goal_state: tuple[int, int] | None = None
    goal_cost: tuple[int, int] | None = None

    while heap:
        solves, actions, _seq, s_mask, m_mask = heapq.heappop(heap)
        state = (s_mask, m_mask)
        if dist.get(state) != (solves, actions):
            continue
        visited += 1
        if visited > max_states:
            raise PlanSearchLimitError(max_states)
        if m_mask & req_mask == req_mask:
            goal_state = state
            goal_cost = (solves, actions)
            break

        # Deterministic neighbour order: releases first (ascending block id),
        # then solves (ascending closure position).
        for k in range(m):
            bit = 1 << k
            if s_mask & bit:
                ns = s_mask ^ bit
                nstate = (ns, m_mask)
                cand = (solves, actions + 1)
                if cand < dist.get(nstate, (10**18, 10**18)):
                    dist[nstate] = cand
                    parent[nstate] = (state, PlanAction("release", closure[k]))
                    counter += 1
                    heapq.heappush(heap, (cand[0], cand[1], counter, ns, m_mask))

        if s_mask.bit_count() >= slots:
            continue  # no free slot for a newly solved block
        for k in range(m):
            bit = 1 << k
            if s_mask & bit:
                continue  # already resident: re-solving is never useful in optimum
            if dep_masks[k] & ~s_mask:
                continue  # a dependency is not simultaneously resident
            ns = s_mask | bit
            nm = m_mask | bit
            nstate = (ns, nm)
            cand = (solves + 1, actions + 1)
            if cand < dist.get(nstate, (10**18, 10**18)):
                dist[nstate] = cand
                parent[nstate] = (state, PlanAction("solve", closure[k]))
                counter += 1
                heapq.heappush(heap, (cand[0], cand[1], counter, ns, nm))

    if goal_state is None or goal_cost is None:
        # The local fan-out pre-check passed, but the exact search exhausted
        # every legal sequence: the slot limit is globally infeasible even
        # when blocks are recomputed (shared-dependency residency pressure).
        local_need = system.minimum_slots_needed(requests)
        raise SlotCapacityError(
            slots,
            local_need,
            detail=(
                "the exact search exhausted all legal release/solve sequences "
                "without delivering every requested block; the local per-block "
                f"bound is {local_need} slots but shared dependencies require "
                "more simultaneous residency"
            ),
        )

    # Reconstruct the action sequence.
    actions_rev: list[PlanAction] = []
    cur = goal_state
    while cur != start:
        prev, action = parent[cur]
        actions_rev.append(action)
        cur = prev
    actions = list(reversed(actions_rev))

    plan = _make_plan(
        system, slots, requested_blocks, closure, actions,
        optimal=True, method="exact-dijkstra", min_solves=goal_cost[0],
    )
    return plan


# --------------------------------------------------------------------------- #
# Deterministic greedy fallback (larger instances; not optimal)
# --------------------------------------------------------------------------- #


def greedy_plan(
    system: BlockSystem,
    requests: Requests = None,
    slots: int = 1,
) -> RecomputePlan:
    """Build a feasible recomputation plan with a demand-driven greedy policy.

    Blocks are swept in descending index (the triangular dependency direction).
    When a block is needed, its missing dependencies are ensured recursively.
    Before a solve, slots are freed by evicting the resident block whose next
    use in the remaining sweep is farthest away (ties: smallest block id).

    The returned plan obeys the slot contract whenever the slot limit admits
    some schedule.  The local fan-out bound ``slots >= minimum_slots_needed``
    is necessary but not sufficient (shared-dependency pressure can make a limit
    globally infeasible even with recomputation); in that case the recursive
    demand loop cannot converge and raises :class:`SlotCapacityError`.  Use
    :func:`plan_recomputation` for the definitive feasibility check and the
    proven-minimum plan on small instances.  The heuristic solve count is not
    guaranteed minimal.
    """
    requested_blocks, closure, _req_mask, idx, m = _prepare(system, requests, slots)
    if not requested_blocks:
        return _make_plan(
            system, slots, requested_blocks, closure, [],
            optimal=False, method="greedy-demand", min_solves=None,
            note="no components requested",
        )

    sweep = sorted(closure, reverse=True)
    # Transitive dependency sets restricted to the closure, for next-use lookups.
    trans: dict[int, set[int]] = {b: set(system.closure([b])) for b in closure}

    actions: list[PlanAction] = []
    resident: set[int] = set()
    sweep_pos = 0
    max_rounds = len(closure) + 4

    def next_use_distance(victim: int) -> int:
        """Earliest upcoming sweep position whose transitive closure needs v.

        Larger value means farther away; ``len(sweep)`` means never again.
        """
        for p in range(sweep_pos + 1, len(sweep)):
            if victim in trans[sweep[p]]:
                return p
        return len(sweep)

    def choose_victim(hard_deps: set[int], soft_protected: frozenset[int]) -> int | None:
        victims = [x for x in resident if x not in hard_deps]
        if not victims:
            return None
        # Evict unprotected blocks first; within a class evict the block whose
        # next use is farthest; ties by smallest block id (deterministic).
        return min(
            victims,
            key=lambda v: (
                1 if v in soft_protected else 0,
                -next_use_distance(v),
                v,
            ),
        )

    def ensure(b: int, soft: frozenset[int] = frozenset()) -> None:
        if b in resident:
            return
        hard_deps = set(system.deps[b])
        # Bring all direct dependencies live.  Nested scheduling may evict an
        # already-ensured sibling, so re-check and re-ensure until the whole
        # dependency set is simultaneously resident.
        for _round in range(max_rounds):
            missing = [j for j in system.deps[b] if j not in resident]
            if not missing:
                break
            for j in missing:
                ensure(j, soft | hard_deps)
        else:  # The demand loop oscillates: the limit is globally infeasible.
            raise SlotCapacityError(
                slots,
                system.minimum_slots_needed(requests),
                detail=(
                    "greedy demand scheduling could not keep all dependencies "
                    "simultaneously resident; the slot limit is likely globally "
                    "infeasible even with recomputation. Run plan_recomputation "
                    "for the exact feasibility verdict, or increase slots"
                ),
            )

        # Make room for b.  Only its direct dependencies are hard-protected;
        # ancestor-pending blocks are soft preferences and may be recomputed.
        while len(resident) >= slots:
            victim = choose_victim(hard_deps, soft)
            if victim is None:
                # Impossible after the slot-capacity pre-check.
                raise SlotCapacityError(slots, len(hard_deps) + 1, b)
            resident.remove(victim)
            actions.append(PlanAction("release", victim))
        actions.append(PlanAction("solve", b))
        resident.add(b)

    for p, b in enumerate(sweep):
        sweep_pos = p
        ensure(b)

    return _make_plan(
        system, slots, requested_blocks, closure, actions,
        optimal=False, method="greedy-demand", min_solves=None,
        note="heuristic schedule; not proven minimum",
    )
