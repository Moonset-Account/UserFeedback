"""Exact small-heap relocation planner.

Decision space (finite and complete for the documented model):

1. Each object that emits references picks one candidate base region
   (``m ** emitters`` assignments).  Objects without outgoing references are
   assigned the first base (their choice cannot affect any encoding).
2. Every movable object receives an aligned start address inside the heap
   that does not overlap fixed objects or already-placed objects.
3. For the resulting layout, every reference is either directly encodable
   from its source object's chosen base, or it needs a private trampoline
   cell.  Each trampoline is placed by an exact small CSP into a free aligned
   slot that is narrow-reachable from its source's base.

The driver runs cost levels ``k = 0, 1, ...`` (maximum trampoline cells).
The first level for which the exhaustive search finds a layout is the
global optimum in trampoline bytes (all cells have the policy's uniform
size, so minimizing cell count minimizes bytes).  Safe lower-bound pruning
and a node budget keep the search bounded; the synthetic test scale is
small enough to prove optimality by exhaustive enumeration.

A deterministic greedy constructor (:func:`plan_heap_greedy`) is provided as
a fast heuristic baseline and as the source of early incumbent layouts.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .codec import (
    aligned_starts,
    intervals_overlap,
    is_narrow_reachable,
    signed_range,
)
from .model import (
    BaseRegion,
    HeapSpec,
    NoFeasibleLayout,
    ObjectSpec,
    Plan,
    PlanError,
    RefRoute,
    SearchLimit,
    TrampolinePlan,
    validate_spec,
)


# ---------------------------------------------------------------------------
# Internal search context
# ---------------------------------------------------------------------------

@dataclass
class _Demand:
    """One trampoline cell that must be placed for one non-direct ref."""

    ref_id: str
    target: str
    size: int
    alignment: int
    allowed: tuple[int, ...]


@dataclass
class _Context:
    spec: HeapSpec
    object_map: dict[str, ObjectSpec]
    base_map: dict[str, BaseRegion]
    order: list[ObjectSpec]          # movable objects in DFS variable order
    domains: dict[str, list[int]]   # aligned candidate starts (ascending)
    fixed_intervals: list[tuple[int, int]]
    tramp_candidates: list[int]
    max_nodes: int
    nodes: int = 0
    # reach_any[base_id][target_id]: whether the target's candidate domain
    # contains at least one address reachable from that base's narrow window.
    reach_any: dict[str, dict[str, bool]] = field(default_factory=dict)

    def tick(self) -> None:
        self.nodes += 1
        if self.nodes > self.max_nodes:
            raise SearchLimit(
                f"exhaustive search exceeded node budget {self.max_nodes}; "
                "reduce heap/object count or raise max_nodes"
            )


def _build_context(spec: HeapSpec, max_nodes: int) -> _Context:
    object_map = {o.id: o for o in spec.objects}
    base_map = {b.id: b for b in spec.bases}

    fixed_intervals = [
        (o.fixed_address, o.fixed_address + o.size)
        for o in spec.objects
        if o.fixed_address is not None
    ]

    domains: dict[str, list[int]] = {}
    movable: list[ObjectSpec] = []
    for o in spec.objects:
        if o.fixed_address is not None:
            continue
        movable.append(o)
        candidates = aligned_starts(
            spec.heap_start, spec.heap_end, o.alignment, o.size
        )
        candidates = [
            a
            for a in candidates
            if not any(
                intervals_overlap(a, a + o.size, fs, fe)
                for fs, fe in fixed_intervals
            )
        ]
        domains[o.id] = candidates

    incoming = {o.id: 0 for o in spec.objects}
    for r in spec.refs:
        incoming[r.target] += 1

    # Most-constrained-first: objects that are targets of many references get
    # addresses early, so forced-trampoline lower bounds prune early.
    order = sorted(
        movable,
        key=lambda o: (-incoming[o.id], len(domains[o.id]), o.id),
    )

    pol = spec.trampoline
    tramp_candidates = aligned_starts(
        spec.heap_start, spec.heap_end, pol.alignment, pol.size
    )

    reach_any: dict[str, dict[str, bool]] = {}
    for b in spec.bases:
        reach_any[b.id] = {
            o.id: any(
                is_narrow_reachable(a, b.base, b.bits)
                for a in domains.get(o.id, [])
            )
            for o in spec.objects
        }

    return _Context(
        spec=spec,
        object_map=object_map,
        base_map=base_map,
        order=order,
        domains=domains,
        fixed_intervals=fixed_intervals,
        tramp_candidates=tramp_candidates,
        max_nodes=max_nodes,
        reach_any=reach_any,
    )


def _all_choices(spec: HeapSpec) -> list[dict[str, str]]:
    """Every base assignment for emitting objects (others take base[0])."""
    emitters: list[str] = []
    for r in spec.refs:
        if r.source not in emitters:
            emitters.append(r.source)
    base_ids = [b.id for b in spec.bases]
    choices: list[dict[str, str]] = []
    for combo in itertools.product(base_ids, repeat=len(emitters)):
        cmap = {oid: bid for oid, bid in zip(emitters, combo)}
        for o in spec.objects:
            cmap.setdefault(o.id, base_ids[0])
        choices.append(cmap)
    return choices


def _slot_assignment_ok(ctx: _Context, choices: dict[str, str]) -> bool:
    """Check narrow-word slots fit the chosen base width and do not collide."""
    seen_ranges: dict[str, list[tuple[int, int]]] = {}
    for r in ctx.spec.refs:
        obj = ctx.object_map[r.source]
        base = ctx.base_map[choices[r.source]]
        width = base.bits // 8
        if r.slot < 0 or r.slot + width > obj.size:
            return False
        lo, hi = r.slot, r.slot + width
        for other_lo, other_hi in seen_ranges.setdefault(r.source, []):
            if lo < other_hi and other_lo < hi:
                return False
        seen_ranges[r.source].append((lo, hi))
    return True


# ---------------------------------------------------------------------------
# Lower bound / leaf construction
# ---------------------------------------------------------------------------

def _build_lb_checks(ctx: _Context, choices: dict[str, str]):
    """Precompute per-ref reachability facts for lower-bound pruning.

    Returns a list of ``(ref, base, domain_contains_reachable)`` where the last
    flag is the static (placement-independent) answer for an unplaced target:
    whether its full candidate domain contains *any* address in the source
    base's narrow window.
    """
    checks = []
    for r in ctx.spec.refs:
        base = ctx.base_map[choices[r.source]]
        domain_any = ctx.reach_any.get(base.id, {}).get(r.target, False)
        checks.append((r, base, domain_any))
    return checks


def _lower_bound(checks, address_of: dict[str, int]) -> int:
    """Sound lower bound on private trampoline cells for a partial layout.

    A reference is forced to a trampoline when its target already has an
    address outside the source base's narrow window, or when *every*
    remaining candidate address of an unplaced target is outside it.  Using
    the unfiltered candidate domain for unplaced targets is optimistic, so
    the bound never overestimates.
    """
    count = 0
    for r, base, domain_any in checks:
        target = r.target
        if target in address_of:
            reachable = is_narrow_reachable(
                address_of[target], base.base, base.bits
            )
        else:
            reachable = domain_any
        if not reachable:
            count += 1
    return count


def _tramp_demands(
    ctx: _Context,
    choices: dict[str, str],
    address_of: dict[str, int],
    occupied: list[tuple[int, int]],
) -> list[_Demand]:
    """Build one trampoline demand per reference that cannot be direct."""
    pol = ctx.spec.trampoline
    demands: list[_Demand] = []
    for r in ctx.spec.refs:
        base = ctx.base_map[choices[r.source]]
        target_addr = address_of[r.target]
        if is_narrow_reachable(target_addr, base.base, base.bits):
            continue
        allowed: list[int] = []
        for q in ctx.tramp_candidates:
            q_end = q + pol.size
            if any(
                intervals_overlap(q, q_end, os_, oe)
                for os_, oe in occupied
            ):
                continue
            if is_narrow_reachable(q, base.base, base.bits):
                allowed.append(q)
        demands.append(
            _Demand(
                ref_id=r.id,
                target=r.target,
                size=pol.size,
                alignment=pol.alignment,
                allowed=tuple(allowed),
            )
        )
    return demands


def _place_trampolines(
    ctx: _Context,
    demands: list[_Demand],
    occupied: list[tuple[int, int]],
) -> dict[int, int] | None:
    """Exact MRV backtracking placement of trampoline cells.

    Returns mapping ``demand index -> address`` or ``None`` if no packing
    exists.
    """
    if not demands:
        return {}

    order = sorted(range(len(demands)), key=lambda i: (len(demands[i].allowed), i))
    assignment: dict[int, int] = {}
    used = list(occupied)

    def dfs(pos: int) -> dict[int, int] | None:
        ctx.tick()
        if pos == len(order):
            return dict(assignment)
        di = order[pos]
        demand = demands[di]
        for q in demand.allowed:
            q_end = q + demand.size
            if any(
                intervals_overlap(q, q_end, us, ue) for us, ue in used
            ):
                continue
            assignment[di] = q
            used.append((q, q_end))
            result = dfs(pos + 1)
            if result is not None:
                return result
            used.pop()
            del assignment[di]
        return None

    return dfs(0)


def _build_plan(
    ctx: _Context,
    choices: dict[str, str],
    address_of: dict[str, int],
    demands: list[_Demand],
    tramp_locations: dict[int, int],
    *,
    optimal: bool,
    strategy: str,
) -> Plan:
    """Assemble the public :class:`Plan` from a complete feasible layout."""
    spec = ctx.spec
    pol = spec.trampoline

    # Canonical trampoline ids in demand (== reference) order.
    tramp_by_ref: dict[str, TrampolinePlan] = {}
    tramp_plans: list[TrampolinePlan] = []
    for di, demand in enumerate(demands):
        tid = f"tramp-{di}"
        addr = tramp_locations[di]
        tp = TrampolinePlan(
            id=tid,
            address=addr,
            size=demand.size,
            alignment=demand.alignment,
            target=demand.target,
            served_refs=(demand.ref_id,),
            pointer_offset=pol.pointer_offset,
            wide_bits=pol.wide_bits,
        )
        tramp_plans.append(tp)
        tramp_by_ref[demand.ref_id] = tp

    routes: list[RefRoute] = []
    for r in spec.refs:
        base = ctx.base_map[choices[r.source]]
        target_addr = address_of[r.target]
        if is_narrow_reachable(target_addr, base.base, base.bits):
            offset = target_addr - base.base
            lo, hi = signed_range(base.bits)
            if not (lo <= offset <= hi):  # pragma: no cover - guarded above
                raise PlanError("internal direct encoding overflow")
            routes.append(
                RefRoute(
                    ref_id=r.id,
                    source=r.source,
                    target=r.target,
                    slot=r.slot,
                    base_id=base.id,
                    narrow_bits=base.bits,
                    encoded_offset=offset,
                    mode="direct",
                    reach_address=target_addr,
                    trampoline_id=None,
                )
            )
        else:
            tp = tramp_by_ref[r.id]
            offset = tp.address - base.base
            lo, hi = signed_range(base.bits)
            if not (lo <= offset <= hi):  # pragma: no cover - allowed set guards
                raise PlanError("internal trampoline encoding overflow")
            routes.append(
                RefRoute(
                    ref_id=r.id,
                    source=r.source,
                    target=r.target,
                    slot=r.slot,
                    base_id=base.id,
                    narrow_bits=base.bits,
                    encoded_offset=offset,
                    mode="trampoline",
                    reach_address=tp.address,
                    trampoline_id=tp.id,
                )
            )

    tramp_bytes = sum(t.size for t in tramp_plans)
    return Plan(
        spec=spec,
        object_addresses=dict(address_of),
        base_choices=dict(choices),
        trampolines=tramp_plans,
        routes=routes,
        trampoline_bytes=tramp_bytes,
        trampoline_count=len(tramp_plans),
        optimal=optimal,
        nodes_explored=ctx.nodes,
        strategy=strategy,
    )


def _complete_layout(
    ctx: _Context,
    choices: dict[str, str],
    address_of: dict[str, int],
    occupied: list[tuple[int, int]],
    budget: int,
    *,
    optimal: bool,
    strategy: str,
) -> Plan | None:
    demands = _tramp_demands(ctx, choices, address_of, occupied)
    if len(demands) > budget:
        return None
    locations = _place_trampolines(ctx, demands, occupied)
    if locations is None:
        return None
    return _build_plan(
        ctx,
        choices,
        address_of,
        demands,
        locations,
        optimal=optimal,
        strategy=strategy,
    )


# ---------------------------------------------------------------------------
# Object placement DFS for one fixed base assignment
# ---------------------------------------------------------------------------

def _direct_score(ctx: _Context, object_id: str, addr: int, choices: dict[str, str]) -> int:
    """Count incoming references of ``object_id`` directly reachable at ``addr``."""
    score = 0
    for r in ctx.spec.refs:
        if r.target != object_id:
            continue
        base = ctx.base_map[choices[r.source]]
        if is_narrow_reachable(addr, base.base, base.bits):
            score += 1
    return score


def _search_assignment(
    ctx: _Context,
    choices: dict[str, str],
    budget: int,
) -> Plan | None:
    if not _slot_assignment_ok(ctx, choices):
        return None

    address_of: dict[str, int] = {
        o.id: o.fixed_address for o in ctx.spec.objects if o.fixed_address is not None
    }
    occupied = list(ctx.fixed_intervals)
    order = ctx.order

    lb_checks = _build_lb_checks(ctx, choices)

    # Root prune: fixed targets already force a minimum number of cells.
    if _lower_bound(lb_checks, address_of) > budget:
        return None

    # Per-assignment candidate ordering that prefers addresses satisfying the
    # most incoming direct references; ties keep address order (deterministic).
    ordered_domains: dict[str, list[int]] = {}
    for obj in order:
        ordered_domains[obj.id] = sorted(
            ctx.domains[obj.id],
            key=lambda a, oid=obj.id: (-_direct_score(ctx, oid, a, choices), a),
        )

    def dfs(pos: int, occupied_now: list[tuple[int, int]]) -> Plan | None:
        ctx.tick()
        if pos == len(order):
            return _complete_layout(
                ctx, choices, address_of, occupied_now, budget,
                optimal=True, strategy="exhaustive",
            )

        obj = order[pos]
        for addr in ordered_domains[obj.id]:
            end = addr + obj.size
            if any(
                intervals_overlap(addr, end, os_, oe) for os_, oe in occupied_now
            ):
                continue
            address_of[obj.id] = addr
            if _lower_bound(lb_checks, address_of) <= budget:
                result = dfs(pos + 1, occupied_now + [(addr, end)])
                if result is not None:
                    return result
            del address_of[obj.id]
        return None

    return dfs(0, occupied)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def plan_heap(
    spec: HeapSpec,
    *,
    max_nodes: int = 1_000_000,
) -> Plan:
    """Find the minimum-trampoline-byte feasible relocation plan.

    The search is exhaustive over aligned object/trampoline placements and all
    per-object base choices for the finite small-heap model documented in the
    README, so a returned plan has ``Plan.optimal is True`` unless the node
    budget is exhausted (in which case :class:`SearchLimit` is raised).

    Raises:
        SpecError: the spec is malformed.
        NoFeasibleLayout: no layout can place all objects/trampolines.
        SearchLimit: the exhaustive search exceeded ``max_nodes``.
    """
    validate_spec(spec)
    if not isinstance(max_nodes, int) or max_nodes <= 0:
        raise ValueError("max_nodes must be a positive int")

    ctx = _build_context(spec, max_nodes)
    assignments = _all_choices(spec)

    # Cost levels: minimum possible number of private trampoline cells is 0.
    upper = len(spec.refs)
    for budget in range(0, upper + 1):
        for choices in assignments:
            plan = _search_assignment(ctx, choices, budget)
            if plan is not None:
                plan.nodes_explored = ctx.nodes
                return plan

    raise NoFeasibleLayout(
        "no feasible heap layout could place all objects and required "
        "trampolines inside the heap"
    )


# ---------------------------------------------------------------------------
# Deterministic greedy baseline (heuristic, not guaranteed optimal)
# ---------------------------------------------------------------------------

def plan_heap_greedy(spec: HeapSpec) -> Plan:
    """Construct a feasible plan with a fast first-fit heuristic.

    Tries several deterministic object orders and keeps the lowest-trampoline
    result.  The trampoline placement itself is solved exactly for the fixed
    object layout.  Returned plans have ``optimal is False``.
    """
    validate_spec(spec)
    ctx = _build_context(spec, max_nodes=200_000)
    base_ids = [b.id for b in spec.bases]

    order_variants = {
        "id": [o.id for o in spec.objects if o.fixed_address is None],
        "size_desc": sorted(
            (o.id for o in spec.objects if o.fixed_address is None),
            key=lambda oid: (-ctx.object_map[oid].size, oid),
        ),
        "size_asc": sorted(
            (o.id for o in spec.objects if o.fixed_address is None),
            key=lambda oid: (ctx.object_map[oid].size, oid),
        ),
    }

    best: Plan | None = None
    for variant, ids in order_variants.items():
        try:
            plan = _greedy_one(ctx, ids, base_ids)
        except SearchLimit:
            continue
        if plan is not None and (
            best is None or plan.trampoline_bytes < best.trampoline_bytes
        ):
            best = plan

    if best is None:
        raise NoFeasibleLayout(
            "greedy constructor could not build a feasible layout"
        )
    best.nodes_explored = ctx.nodes
    return best


def _greedy_one(
    ctx: _Context, order_ids: list[str], base_ids: list[str]
) -> Plan | None:
    address_of: dict[str, int] = {
        o.id: o.fixed_address for o in ctx.spec.objects if o.fixed_address is not None
    }
    occupied = list(ctx.fixed_intervals)

    for oid in order_ids:
        obj = ctx.object_map[oid]
        placed = False
        for addr in ctx.domains[oid]:  # ascending earliest-fit
            end = addr + obj.size
            if any(
                intervals_overlap(addr, end, os_, oe) for os_, oe in occupied
            ):
                continue
            address_of[oid] = addr
            occupied.append((addr, end))
            placed = True
            break
        if not placed:
            return None

    # Per-emitter base choice: independently maximize directly-encodable refs.
    choices: dict[str, str] = {o.id: base_ids[0] for o in ctx.spec.objects}
    emitters = []
    for r in ctx.spec.refs:
        if r.source not in emitters:
            emitters.append(r.source)
    for eid in emitters:
        best_base = base_ids[0]
        best_direct = -1
        for bid in base_ids:  # spec order gives deterministic tie-break
            base = ctx.base_map[bid]
            direct = sum(
                1
                for r in ctx.spec.refs
                if r.source == eid
                and is_narrow_reachable(
                    address_of[r.target], base.base, base.bits
                )
            )
            if direct > best_direct:
                best_direct = direct
                best_base = bid
        choices[eid] = best_base

    if not _slot_assignment_ok(ctx, choices):
        return None

    return _complete_layout(
        ctx, choices, address_of, occupied,
        budget=len(ctx.spec.refs),
        optimal=False, strategy=f"greedy:{len(order_ids)}",
    )
