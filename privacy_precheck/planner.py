"""Minimum-cost legal plan search for arithmetic graphs (<= 10 nodes).

Search model (abstract, cost-optimal)
-------------------------------------
A search state holds the pool of *representation profiles* currently
available.  A profile is one concrete way of representing a graph node:
``(node, level, scale_exp, propagated value/error bounds, error sources,
transform age)``.  Profiles are reusable: two consumers needing the same
profile bind the same record and pay no extra transform cost.

Actions:

* ``input`` profiles exist from the initial ciphertext specifications;
* ``compute_add`` / ``compute_mul`` compute a graph node once from two pool
  profiles.  Addition rejects operands whose ``(level, scale_exp)`` differ;
  multiplication accumulates exponents per the ruleset and propagates
  interval errors, adding post-multiplication rounding at the new scale;
* ``transform_down`` / ``transform_scale`` derive a NEW profile from an
  existing one by applying a catalog rule and charge the rule cost.  The
  source profile stays in the abstract pool: this models the allowed fork of
  an intermediate into different representations and free reuse.  Forking
  itself has no transform fee.

Dijkstra over canonicalised states (non-negative edge costs) returns the
minimum-cost state that computes all designated outputs with bounds inside
their tolerances; ``(cost, transform_count)`` is the deterministic
tie-break.

Concrete schedule compilation + release semantics
-------------------------------------------------
The abstract history is compiled into an ordered concrete :class:`Plan` with
unique instance ids.  Every abstract transform edge ``P -> C`` is realised as
``fork(P) -> F`` followed by ``transform(F) -> C``: the transform releases the
fork copy ``F``, while the canonical profile instance ``P`` remains available
to every compute that uses it.  Thus the emitted schedule never consumes a
released instance.  :func:`validate_plan` independently re-simulates the
concrete schedule and enforces exactly that release rule (a hand-built order
that consumes a released instance is rejected).
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, replace
from typing import Any, Iterable

from .bounds import (
    add_bounds,
    close_enough,
    mul_bounds,
    rounding_addition,
    validate_request,
)
from .model import (
    Bound,
    ConstraintCheck,
    FailureReport,
    Plan,
    PrecheckRequest,
    PrecheckResult,
    Step,
)

_PREC_EPS = 1e-12
_FORK_ID_BASE = 10_000_000


# ---------------------------------------------------------------------------
# Internal search structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Prof:
    """An abstract representation profile in the reusable pool."""

    pid: int
    node: str
    level: int
    exp: int
    v: float
    e: float
    sources: frozenset[str]
    age: int
    origin: str  # input | compute_add | compute_mul | transform_down | transform_scale


@dataclass
class SState:
    profiles: tuple[Prof, ...]
    done: frozenset[str]
    steps: tuple[Step, ...]
    cost: float
    ntrans: int
    next_pid: int


def _precision_ok(e: float, tol: float | None, min_level: int | None,
                   level: int) -> bool:
    if min_level is not None and level < min_level:
        return False
    if tol is None:
        return True
    return e <= tol + _PREC_EPS * max(1.0, abs(tol))


def _best_output_art(st: SState, output: str) -> Prof | None:
    candidates = [p for p in st.profiles if p.node == output]
    if not candidates:
        return None
    return min(candidates, key=lambda p: (p.e, -p.level, p.pid))


def _is_goal(req: PrecheckRequest, st: SState) -> bool:
    for out in req.graph.outputs:
        if out not in st.done:
            return False
        prof = _best_output_art(st, out)
        if prof is None:
            return False
        tol = req.tolerance_for(out)
        if not _precision_ok(prof.e, tol, req.min_output_level, prof.level):
            return False
    return True


def _is_all_done(req: PrecheckRequest, st: SState) -> bool:
    return all(o in st.done for o in req.graph.outputs)


def _state_key(st: SState) -> tuple[Any, ...]:
    """Dominance key: computed nodes plus the multiset of profile attributes.

    Pids and step history are excluded; ``age`` is included because it drives
    the transform-chain cap.
    """
    canon = tuple(
        sorted(
            (
                p.node,
                p.level,
                p.exp,
                p.e,
                p.age,
                tuple(sorted(p.sources)),
            )
            for p in st.profiles
        )
    )
    return (st.done, canon)


def mul_output_state(
    req: PrecheckRequest, l1: int, e1: int, l2: int, e2: int
) -> tuple[int, int]:
    """Derive multiplication output ``(level, scale_exp)`` from operands."""
    rules = req.rules
    e_out = e1 + e2 + rules.mul_exp_delta
    if rules.mul_exp_map:
        em = rules.mul_exp_map
        if (e1, e2) in em:
            e_out = em[(e1, e2)]
        elif (e2, e1) in em:
            e_out = em[(e2, e1)]
    mode = rules.mul_level_mode
    if mode == "max":
        l_out = max(l1, l2)
    elif mode == "left":
        l_out = l1
    elif mode == "right":
        l_out = l2
    else:
        l_out = min(l1, l2)
    return l_out, e_out


# ---------------------------------------------------------------------------
# Initial state and action successors
# ---------------------------------------------------------------------------


def _initial_state(req: PrecheckRequest) -> SState:
    profiles: list[Prof] = []
    steps: list[Step] = []
    pid = 0
    for n in req.graph.nodes:
        if n.kind != "input":
            continue
        c = n.ciphertext
        assert c is not None  # validated upstream
        prof = Prof(
            pid=pid,
            node=n.id,
            level=c.level,
            exp=c.scale_exp,
            v=c.abs_value,
            e=c.error_bound,
            sources=frozenset({n.id}),
            age=0,
            origin="input",
        )
        profiles.append(prof)
        steps.append(
            Step(
                seq=len(steps),
                kind="input",
                node=n.id,
                consumed=(),
                created=(pid,),
                cost=0.0,
                transform=False,
                level=c.level,
                scale_exp=c.scale_exp,
                value_bound=c.abs_value,
                error_bound=c.error_bound,
                note="initial ciphertext specification",
            )
        )
        pid += 1
    done = frozenset(n.id for n in req.graph.nodes if n.kind == "input")
    return SState(
        profiles=tuple(profiles),
        done=done,
        steps=tuple(steps),
        cost=0.0,
        ntrans=0,
        next_pid=pid,
    )


def _compute_successor(
    req: PrecheckRequest,
    st: SState,
    node_id: str,
    kind: str,
    p1: Prof,
    p2: Prof,
) -> SState | None:
    if kind == "add":
        if p1.level != p2.level or p1.exp != p2.exp:
            return None
        v_out, e_out = add_bounds(p1.v, p1.e, p2.v, p2.e)
        l_out, x_out = p1.level, p1.exp
        note = (
            f"add aligned at level={l_out} scale_exp={x_out}: "
            f"E={p1.e:.12g}+{p2.e:.12g}"
        )
    else:
        v_out, e_prop = mul_bounds(p1.v, p1.e, p2.v, p2.e)
        l_out, x_out = mul_output_state(req, p1.level, p1.exp, p2.level, p2.exp)
        e_round = rounding_addition(
            req.rules.scale_base, x_out, req.rules.mul_round_half
        )
        e_out = e_prop + e_round
        note = (
            f"mul exp {p1.exp}+{p2.exp}->{x_out}, level->{l_out}; "
            f"propagated E={e_prop:.12g}"
            + (f" + post-rounding {e_round:.12g} at scale 2^{x_out}" if e_round else "")
        )

    pid = st.next_pid
    prof = Prof(
        pid=pid,
        node=node_id,
        level=l_out,
        exp=x_out,
        v=v_out,
        e=e_out,
        sources=p1.sources | p2.sources,
        age=0,
        origin=f"compute_{kind}",
    )
    step = Step(
        seq=len(st.steps),
        kind=f"compute_{kind}",
        node=node_id,
        consumed=(p1.pid, p2.pid),
        created=(pid,),
        cost=0.0,
        transform=False,
        level=l_out,
        scale_exp=x_out,
        value_bound=v_out,
        error_bound=e_out,
        note=note,
        detail={"operand_pids": [p1.pid, p2.pid], "operand_nodes": list(
            req.graph.node_map()[node_id].inputs)},
    )
    return SState(
        profiles=st.profiles + (prof,),
        done=st.done | {node_id},
        steps=st.steps + (step,),
        cost=st.cost,
        ntrans=st.ntrans,
        next_pid=pid + 1,
    )


def _transform_successor(
    req: PrecheckRequest,
    st: SState,
    prof: Prof,
    rule: Any,
    kind: str,
) -> SState | None:
    if prof.age >= req.max_chain:
        return None
    if kind == "transform_down":
        l_new = rule.to_level
        x_new = prof.exp
        e_new = prof.e * rule.error_factor + rounding_addition(
            req.rules.scale_base, x_new, rule.round_half
        )
        note = (
            f"down {rule.id}: level {prof.level}->{l_new}, exp stays {prof.exp}; "
            f"cost={rule.cost:g}"
        )
    else:
        l_new = prof.level
        x_new = rule.to_exp
        e_new = prof.e * rule.error_factor + rounding_addition(
            req.rules.scale_base, x_new, rule.round_half
        )
        note = (
            f"scale {rule.id}: exp {prof.exp}->{x_new} at level {prof.level}; "
            f"rounding added; cost={rule.cost:g}"
        )

    pid = st.next_pid
    child = Prof(
        pid=pid,
        node=prof.node,
        level=l_new,
        exp=x_new,
        v=prof.v,  # transforms preserve the plaintext value bound
        e=e_new,
        sources=prof.sources,
        age=prof.age + 1,
        origin=kind,
    )
    # Reuse / dominance pruning.  The child is redundant when the pool already
    # holds a profile of the same node at the same (level, scale) coordinate
    # and error source set with:
    #   * an error bound no larger than the child's (no worse precision), and
    #   * transform age no larger (at least as much remaining chain budget).
    # The existing profile can serve every future use of the child (this is the
    # "same node/level/scale/source representation is reusable" rule), while
    # the successor would only add cost and a dominated profile.  This also
    # collapses non-improving rule self-loops and converging transform paths.
    for existing in st.profiles:
        if (
            existing.node == child.node
            and existing.level == child.level
            and existing.exp == child.exp
            and existing.sources == child.sources
            and existing.age <= child.age
            and existing.e <= e_new + _PREC_EPS * max(1.0, abs(e_new))
        ):
            return None
    step = Step(
        seq=len(st.steps),
        kind=kind,
        node=prof.node,
        consumed=(prof.pid,),
        created=(pid,),
        rule_id=rule.id,
        cost=float(rule.cost),
        transform=True,
        level=l_new,
        scale_exp=x_new,
        value_bound=prof.v,
        error_bound=e_new,
        note=note,
        detail={
            "rule_id": rule.id,
            "from_level": prof.level,
            "to_level": l_new,
            "from_exp": prof.exp,
            "to_exp": x_new,
        },
    )
    # Abstract pool: the source profile is retained (fork/reuse semantics).
    return SState(
        profiles=st.profiles + (child,),
        done=st.done,
        steps=st.steps + (step,),
        cost=st.cost + float(rule.cost),
        ntrans=st.ntrans + 1,
        next_pid=pid + 1,
    )


def _successors(req: PrecheckRequest, st: SState) -> Iterable[SState]:
    if len(st.steps) >= req.max_steps:
        return ()

    for node in req.graph.nodes:
        if node.kind == "input" or node.id in st.done:
            continue
        if any(p not in st.done for p in node.inputs):
            continue
        p1_id, p2_id = node.inputs
        pool1 = [p for p in st.profiles if p.node == p1_id]
        pool2 = [p for p in st.profiles if p.node == p2_id]
        for p1 in pool1:
            for p2 in pool2:
                ns = _compute_successor(req, st, node.id, node.kind, p1, p2)
                if ns is not None:
                    yield ns

    for prof in st.profiles:
        for rule in req.rules.down_rules:
            if rule.from_level == prof.level:
                ns = _transform_successor(req, st, prof, rule, "transform_down")
                if ns is not None:
                    yield ns
        for rule in req.rules.scale_rules:
            if rule.at_level == prof.level and (
                rule.from_exp is None or rule.from_exp == prof.exp
            ):
                ns = _transform_successor(req, st, prof, rule, "transform_scale")
                if ns is not None:
                    yield ns


# ---------------------------------------------------------------------------
# Dijkstra search
# ---------------------------------------------------------------------------


@dataclass
class SearchOutcome:
    goal: SState | None
    expansions: int
    truncated: bool
    exhausted: bool
    best_done: SState | None


def _precision_score(req: PrecheckRequest, st: SState) -> tuple[float, float]:
    worst_ratio = 0.0
    total_e = 0.0
    for out in req.graph.outputs:
        prof = _best_output_art(st, out)
        if prof is None:
            return (float("inf"), float("inf"))
        total_e += prof.e
        tol = req.tolerance_for(out)
        if tol is not None and tol > 0:
            worst_ratio = max(worst_ratio, prof.e / tol)
    return (worst_ratio, total_e)


def run_search(req: PrecheckRequest) -> SearchOutcome:
    init = _initial_state(req)
    best_cost: dict[tuple[Any, ...], float] = {_state_key(init): 0.0}
    pq: list[tuple[float, int, int, SState]] = []
    counter = itertools.count()
    heapq.heappush(pq, (0.0, 0, next(counter), init))

    expansions = 0
    best_done: SState | None = None
    best_done_score: tuple[float, float] = (float("inf"), float("inf"))

    while pq:
        cost, ntrans, _seq, st = heapq.heappop(pq)
        key = _state_key(st)
        if cost > best_cost.get(key, float("inf")) + 1e-15:
            continue
        expansions += 1
        if expansions > req.max_expansions:
            return SearchOutcome(
                goal=None, expansions=expansions, truncated=True,
                exhausted=False, best_done=best_done,
            )

        if _is_goal(req, st):
            return SearchOutcome(
                goal=st, expansions=expansions, truncated=False,
                exhausted=True, best_done=best_done,
            )

        if _is_all_done(req, st):
            score = _precision_score(req, st)
            if score < best_done_score:
                best_done_score = score
                best_done = st

        for ns in _successors(req, st):
            if len(ns.steps) > req.max_steps:
                continue
            nk = _state_key(ns)
            nc = ns.cost
            if nc < best_cost.get(nk, float("inf")):
                best_cost[nk] = nc
                heapq.heappush(pq, (nc, ns.ntrans, next(counter), ns))

    return SearchOutcome(
        goal=None, expansions=expansions, truncated=False,
        exhausted=True, best_done=best_done,
    )


# ---------------------------------------------------------------------------
# Concrete plan compilation (fork-per-transform-edge, release-safe)
# ---------------------------------------------------------------------------


def _sources_map(st: SState) -> dict[int, tuple[str, ...]]:
    return {p.pid: tuple(sorted(p.sources)) for p in st.profiles}


def compile_plan(req: PrecheckRequest, st: SState) -> Plan:
    """Compile an abstract winning state into an ordered concrete Plan.

    Profile pids are used directly as concrete instance ids.  Each abstract
    transform edge gets a fresh fork instance (id >= ``_FORK_ID_BASE``) that
    is the actual transform source and is released by the transform; the
    canonical profile instance is never released and stays reusable.
    """
    prof_sources = _sources_map(st)
    # Descriptor of every profile pid, taken from the abstract step that
    # created it (the step carries the created representation's bounds).
    pid_desc: dict[int, dict[str, Any]] = {}
    concrete: list[Step] = []
    fork_ids = itertools.count(_FORK_ID_BASE)

    for s in st.steps:
        if s.kind in ("input", "compute_add", "compute_mul"):
            for pid in s.created:
                pid_desc[pid] = {
                    "node": s.node, "level": s.level, "exp": s.scale_exp,
                    "v": s.value_bound, "e": s.error_bound,
                }
            concrete.append(replace(s, seq=len(concrete)))
        elif s.kind in ("transform_down", "transform_scale"):
            parent_pid = s.consumed[0]
            child_pid = s.created[0]
            parent = pid_desc.get(parent_pid)
            if parent is None:  # defensive: should never happen
                raise RuntimeError(f"compile: missing parent profile {parent_pid}")
            fid = next(fork_ids)
            fork_step = Step(
                seq=len(concrete),
                kind="fork",
                node=s.node,
                consumed=(parent_pid,),
                created=(fid,),
                cost=0.0,
                transform=False,
                level=parent["level"],
                scale_exp=parent["exp"],
                value_bound=parent["v"],
                error_bound=parent["e"],
                note=f"fork {s.node} representation before rule {s.rule_id}",
            )
            concrete.append(fork_step)
            concrete.append(replace(s, seq=len(concrete), consumed=(fid,)))
            pid_desc[child_pid] = {
                "node": s.node, "level": s.level, "exp": s.scale_exp,
                "v": s.value_bound, "e": s.error_bound,
            }
        else:  # pragma: no cover - abstract history has no other kinds
            concrete.append(replace(s, seq=len(concrete)))

    for i, step in enumerate(concrete):
        step.seq = i

    # Output bounds from the goal-selected profiles.
    output_bounds: dict[str, Bound] = {}
    for out in req.graph.outputs:
        prof = _best_output_art(st, out)
        if prof is not None:
            output_bounds[out] = Bound(
                node=out,
                level=prof.level,
                scale_exp=prof.exp,
                value_bound=prof.v,
                error_bound=prof.e,
                error_sources=tuple(sorted(prof.sources)),
            )

    # Trace bounds for every concrete created instance, with source tags.
    uid_sources: dict[int, tuple[str, ...]] = {}
    node_bounds: dict[str, list[Bound]] = {}
    for step in concrete:
        if step.kind == "input":
            srcs = (step.node,)
        elif step.kind in ("compute_add", "compute_mul"):
            src_set: set[str] = set()
            for u in step.consumed:
                src_set.update(uid_sources.get(u, ()))
            srcs = tuple(sorted(src_set))
        else:  # transform / fork inherit the source instance's sources
            srcs = uid_sources.get(step.consumed[0], ()) if step.consumed else ()
        for uid in step.created:
            if uid < _FORK_ID_BASE and uid in prof_sources:
                uid_sources[uid] = prof_sources[uid]
            else:
                uid_sources[uid] = srcs
        node_bounds.setdefault(step.node, []).append(
            Bound(
                node=step.node,
                level=step.level,
                scale_exp=step.scale_exp,
                value_bound=step.value_bound,
                error_bound=step.error_bound,
                error_sources=srcs,
            )
        )

    rules_used: dict[str, int] = {}
    for step in concrete:
        if step.transform and step.rule_id:
            rules_used[step.rule_id] = rules_used.get(step.rule_id, 0) + 1

    plan = Plan(
        cost=st.cost,
        transform_count=st.ntrans,
        steps=concrete,
        output_bounds=output_bounds,
        node_bounds=node_bounds,
        rules_used=rules_used,
    )
    plan.validation_errors = validate_plan(req, plan)
    return plan


# ---------------------------------------------------------------------------
# Independent plan validator (release semantics + arithmetic re-simulation)
# ---------------------------------------------------------------------------


def validate_plan(req: PrecheckRequest, plan: Plan) -> list[str]:
    """Re-simulate ``plan`` against ``req``.

    Returns a list of human-readable errors; an empty list means the plan is a
    legal, internally consistent schedule that respects the release rule and
    reaches the requested precision (when a tolerance is supplied).
    """
    errors: list[str] = []
    node_map = req.graph.node_map()
    rules = req.rules

    live: dict[int, dict[str, Any]] = {}
    released_at: dict[int, int] = {}
    computed: set[str] = set()
    input_nodes: set[str] = set()
    seen_uids: set[int] = set()
    total_cost = 0.0
    total_transforms = 0

    for s in plan.steps:
        seq = s.seq

        if s.kind == "input":
            n = node_map.get(s.node)
            if n is None or n.kind != "input" or n.ciphertext is None:
                errors.append(f"step {seq}: input step for unknown/non-input node {s.node!r}")
                continue
            c = n.ciphertext
            if len(s.created) != 1:
                errors.append(f"step {seq}: input step must create exactly one instance")
            for uid in s.created:
                if uid in seen_uids:
                    errors.append(f"step {seq}: duplicate instance id {uid}")
                seen_uids.add(uid)
                if not (
                    s.level == c.level
                    and s.scale_exp == c.scale_exp
                    and close_enough(s.value_bound, c.abs_value)
                    and close_enough(s.error_bound, c.error_bound)
                ):
                    errors.append(
                        f"step {seq}: input bounds/state for {s.node} do not match spec "
                        f"(step=({s.level},{s.scale_exp},{s.value_bound},"
                        f"{s.error_bound}) spec=({c.level},{c.scale_exp},"
                        f"{c.abs_value},{c.error_bound}))"
                    )
                live[uid] = {
                    "uid": uid, "node": s.node, "level": s.level,
                    "exp": s.scale_exp, "v": s.value_bound, "e": s.error_bound,
                }
            input_nodes.add(s.node)
            continue

        if s.kind in ("compute_add", "compute_mul"):
            n = node_map.get(s.node)
            if n is None:
                errors.append(f"step {seq}: compute for unknown node {s.node!r}")
                continue
            expected_kind = "add" if s.kind == "compute_add" else "mul"
            if n.kind != expected_kind:
                errors.append(f"step {seq}: step kind {s.kind} does not match node kind {n.kind}")
            if s.node in computed:
                errors.append(f"step {seq}: node {s.node!r} computed more than once")
            if len(s.consumed) != 2 or len(s.created) != 1:
                errors.append(f"step {seq}: compute step needs 2 consumed and 1 created instance")
                continue
            descs: list[dict[str, Any]] = []
            for port, uid in enumerate(s.consumed):
                if uid in released_at:
                    errors.append(
                        f"step {seq}: node {s.node!r} consumes instance {uid} which was "
                        f"released at step {released_at[uid]} (release rule violation)"
                    )
                if uid not in live:
                    errors.append(f"step {seq}: consumed instance {uid} is not live")
                    continue
                d = live[uid]
                expected_parent = n.inputs[port] if port < len(n.inputs) else None
                if d["node"] != expected_parent:
                    errors.append(
                        f"step {seq}: port {port} of {s.node} expects node "
                        f"{expected_parent!r} but instance {uid} belongs to {d['node']!r}"
                    )
                descs.append(d)
            if len(descs) == 2:
                d1, d2 = descs
                if s.kind == "compute_add":
                    if d1["level"] != d2["level"] or d1["exp"] != d2["exp"]:
                        errors.append(
                            f"step {seq}: add {s.node} inputs not same level/scale: "
                            f"({d1['level']},{d1['exp']}) vs ({d2['level']},{d2['exp']})"
                        )
                    v_exp, e_exp = add_bounds(d1["v"], d1["e"], d2["v"], d2["e"])
                    l_exp, x_exp = d1["level"], d1["exp"]
                else:
                    v_exp, e_prop = mul_bounds(d1["v"], d1["e"], d2["v"], d2["e"])
                    l_exp, x_exp = mul_output_state(
                        req, d1["level"], d1["exp"], d2["level"], d2["exp"]
                    )
                    e_round = rounding_addition(
                        rules.scale_base, x_exp, rules.mul_round_half
                    )
                    e_exp = e_prop + e_round
                if not (
                    s.level == l_exp and s.scale_exp == x_exp
                    and close_enough(s.value_bound, v_exp)
                    and close_enough(s.error_bound, e_exp, rel_tol=1e-8, abs_tol=1e-10)
                ):
                    errors.append(
                        f"step {seq}: recorded result for {s.node} does not match "
                        f"re-simulation: recorded=({s.level},{s.scale_exp},"
                        f"{s.value_bound!r},{s.error_bound!r}) expected=({l_exp},"
                        f"{x_exp},{v_exp!r},{e_exp!r})"
                    )
            for uid in s.created:
                if uid in seen_uids:
                    errors.append(f"step {seq}: duplicate instance id {uid}")
                seen_uids.add(uid)
                live[uid] = {
                    "uid": uid, "node": s.node, "level": s.level,
                    "exp": s.scale_exp, "v": s.value_bound, "e": s.error_bound,
                }
            computed.add(s.node)
            continue

        if s.kind in ("transform_down", "transform_scale"):
            if s.rule_id is None:
                errors.append(f"step {seq}: transform without rule id")
                continue
            if len(s.consumed) != 1 or len(s.created) != 1:
                errors.append(f"step {seq}: transform needs 1 consumed and 1 created")
                continue
            src_uid = s.consumed[0]
            if src_uid in released_at:
                errors.append(
                    f"step {seq}: transform source instance {src_uid} already released "
                    f"at step {released_at[src_uid]}"
                )
            src = live.get(src_uid)
            if src is None:
                errors.append(f"step {seq}: transform source {src_uid} is not live")
                continue
            rule = (
                rules.down_by_id(s.rule_id)
                if s.kind == "transform_down"
                else rules.scale_by_id(s.rule_id)
            )
            if rule is None:
                errors.append(f"step {seq}: unknown rule {s.rule_id!r}")
                continue
            if s.kind == "transform_down":
                if rule.from_level != src["level"]:
                    errors.append(
                        f"step {seq}: down rule {rule.id} not applicable at level "
                        f"{src['level']} (requires {rule.from_level})"
                    )
                l_new, x_new = rule.to_level, src["exp"]
                e_new = src["e"] * rule.error_factor + rounding_addition(
                    rules.scale_base, x_new, rule.round_half
                )
            else:
                if rule.at_level != src["level"]:
                    errors.append(
                        f"step {seq}: scale rule {rule.id} not applicable at level "
                        f"{src['level']} (requires {rule.at_level})"
                    )
                if rule.from_exp is not None and rule.from_exp != src["exp"]:
                    errors.append(
                        f"step {seq}: scale rule {rule.id} requires exp "
                        f"{rule.from_exp}, source exp is {src['exp']}"
                    )
                l_new, x_new = src["level"], rule.to_exp
                e_new = src["e"] * rule.error_factor + rounding_addition(
                    rules.scale_base, x_new, rule.round_half
                )
            total_cost += float(rule.cost)
            total_transforms += 1
            if not (
                s.level == l_new and s.scale_exp == x_new
                and close_enough(s.value_bound, src["v"])
                and close_enough(s.error_bound, e_new, rel_tol=1e-8, abs_tol=1e-10)
                and close_enough(s.cost, rule.cost)
                and s.transform
            ):
                errors.append(
                    f"step {seq}: transform result/cost mismatch for rule {rule.id}: "
                    f"recorded=({s.level},{s.scale_exp},{s.error_bound!r},"
                    f"cost={s.cost}) expected=({l_new},{x_new},{e_new!r},"
                    f"cost={rule.cost})"
                )
            del live[src_uid]
            released_at[src_uid] = seq
            new_uid = s.created[0]
            if new_uid in seen_uids:
                errors.append(f"step {seq}: duplicate instance id {new_uid}")
            seen_uids.add(new_uid)
            live[new_uid] = {
                "uid": new_uid, "node": s.node, "level": l_new,
                "exp": x_new, "v": src["v"], "e": e_new,
            }
            continue

        if s.kind == "fork":
            if len(s.consumed) != 1 or len(s.created) != 1:
                errors.append(f"step {seq}: fork needs 1 consumed and 1 created")
                continue
            src = live.get(s.consumed[0])
            if src is None:
                errors.append(f"step {seq}: fork source {s.consumed[0]} is not live")
                continue
            new_uid = s.created[0]
            if new_uid in seen_uids:
                errors.append(f"step {seq}: duplicate instance id {new_uid}")
            seen_uids.add(new_uid)
            live[new_uid] = dict(src, uid=new_uid)
            if not (
                s.level == src["level"] and s.scale_exp == src["exp"]
                and close_enough(s.value_bound, src["v"])
                and close_enough(s.error_bound, src["e"])
            ):
                errors.append(f"step {seq}: fork descriptor does not copy source bounds")
            continue

        errors.append(f"step {seq}: unknown step kind {s.kind!r}")

    if not close_enough(plan.cost, total_cost, rel_tol=1e-9, abs_tol=1e-9):
        errors.append(f"plan cost {plan.cost!r} != re-simulated cost {total_cost!r}")
    if plan.transform_count != total_transforms:
        errors.append(
            f"plan transform_count {plan.transform_count} != re-simulated {total_transforms}"
        )

    for out in req.graph.outputs:
        if out not in computed and out not in input_nodes:
            errors.append(f"output {out!r} is never computed")
            continue
        bound = plan.output_bounds.get(out)
        if bound is None:
            errors.append(f"output {out!r} missing output_bound in plan")
            continue
        matching = [
            d for d in live.values()
            if d["node"] == out
            and d["level"] == bound.level
            and d["exp"] == bound.scale_exp
            and close_enough(d["e"], bound.error_bound, rel_tol=1e-8, abs_tol=1e-10)
        ]
        if not matching:
            errors.append(f"output {out!r}: output_bound does not correspond to a live instance")
        tol = req.tolerance_for(out)
        if tol is not None and bound.error_bound > tol + _PREC_EPS * max(1.0, abs(tol)):
            errors.append(
                f"output {out!r}: error bound {bound.error_bound:.12g} exceeds "
                f"tolerance {tol:g}"
            )
        if req.min_output_level is not None and bound.level < req.min_output_level:
            errors.append(
                f"output {out!r}: level {bound.level} below min_output_level "
                f"{req.min_output_level}"
            )

    return errors


# ---------------------------------------------------------------------------
# Reachability analysis and failure diagnosis
# ---------------------------------------------------------------------------


def compute_reachable_states(
    req: PrecheckRequest,
) -> tuple[dict[str, set[tuple[int, int]]], dict[str, set[tuple[int, int]]]]:
    """Compute birth-state possibilities and transform-reachable states."""
    nodes = req.graph.nodes
    birth: dict[str, set[tuple[int, int]]] = {}

    for _ in range(len(nodes) + 2):
        changed = False
        for n in nodes:
            if n.kind == "input":
                assert n.ciphertext is not None
                new = {(n.ciphertext.level, n.ciphertext.scale_exp)}
            elif n.kind == "add":
                p1, p2 = n.inputs
                new = {st for st in birth.get(p1, ()) if st in birth.get(p2, ())}
            else:
                p1, p2 = n.inputs
                new = set()
                for l1, e1 in birth.get(p1, ()):
                    for l2, e2 in birth.get(p2, ()):
                        new.add(mul_output_state(req, l1, e1, l2, e2))
            if new != birth.get(n.id):
                birth[n.id] = new
                changed = True
        if not changed:
            break

    reachable: dict[str, set[tuple[int, int]]] = {}
    for nid, seeds in birth.items():
        seen: set[tuple[int, int]] = set(seeds)
        stack = list(seeds)
        while stack:
            level, exp = stack.pop()
            for r in req.rules.down_rules:
                if r.from_level == level and r.to_level < level:
                    nxt = (r.to_level, exp)
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            for r in req.rules.scale_rules:
                if r.at_level == level and (r.from_exp is None or r.from_exp == exp):
                    nxt = (level, r.to_exp)
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
        reachable[nid] = seen
    return birth, reachable


def _diagnose(req: PrecheckRequest, outcome: SearchOutcome) -> FailureReport:
    _birth, reachable = compute_reachable_states(req)
    checks: list[ConstraintCheck] = []

    alignment_ok = True
    alignment_parts: list[str] = []
    blocking_add: str | None = None
    for n in req.graph.nodes:
        if n.kind != "add":
            continue
        p1, p2 = n.inputs
        common = reachable.get(p1, set()) & reachable.get(p2, set())
        if not common:
            alignment_ok = False
            blocking_add = n.id
            alignment_parts.append(
                f"add {n.id!r} cannot align {p1} states "
                f"{sorted(reachable.get(p1, set()))[:8]} with {p2} states "
                f"{sorted(reachable.get(p2, set()))[:8]}"
            )
    checks.append(
        ConstraintCheck(
            name="add_alignment",
            ok=alignment_ok,
            detail=(
                "all add operands share a reachable (level, scale) state"
                if alignment_ok
                else "; ".join(alignment_parts)
            ),
            exhausted=not alignment_ok,
        )
    )

    floor_ok = True
    floor_detail = "no min_output_level requested"
    if req.min_output_level is not None:
        bad = []
        for out in req.graph.outputs:
            states = reachable.get(out, set())
            if not any(lvl >= req.min_output_level for lvl, _e in states):
                floor_ok = False
                bad.append(
                    f"{out}: reachable levels {sorted({l for l, _ in states})} "
                    f"all below {req.min_output_level}"
                )
        floor_detail = (
            f"outputs can stay at level >= {req.min_output_level}"
            if floor_ok else "; ".join(bad)
        )
    checks.append(
        ConstraintCheck(
            name="output_level_floor", ok=floor_ok, detail=floor_detail,
            exhausted=not floor_ok,
        )
    )

    per_output: dict[str, dict[str, Any]] = {}
    precision_ok = True
    precision_parts: list[str] = []
    best_plan: Plan | None = None
    best_st = outcome.best_done
    if best_st is not None:
        try:
            best_plan = compile_plan(req, best_st)
        except Exception:  # pragma: no cover - diagnosis must never raise
            best_plan = None
    for out in req.graph.outputs:
        tol = req.tolerance_for(out)
        prof = _best_output_art(best_st, out) if best_st is not None else None
        if prof is None:
            precision_ok = False
            per_output[out] = {"best_error": None, "tolerance": tol, "status": "unreachable"}
            precision_parts.append(f"output {out!r}: no computable representation")
            continue
        info = {
            "best_error": prof.e,
            "best_level": prof.level,
            "best_scale_exp": prof.exp,
            "value_bound": prof.v,
            "tolerance": tol,
            "slack": (None if tol is None else tol - prof.e),
        }
        per_output[out] = info
        if tol is not None and prof.e > tol + _PREC_EPS * max(1.0, abs(tol)):
            precision_ok = False
            precision_parts.append(
                f"output {out!r}: best achievable E={prof.e:.12g} at "
                f"(level={prof.level},exp={prof.exp}) > tolerance {tol:g} "
                f"(gap={prof.e - tol:.12g})"
            )
        elif tol is not None:
            precision_parts.append(
                f"output {out!r}: best E={prof.e:.12g} <= tolerance {tol:g}"
            )
        else:
            precision_parts.append(f"output {out!r}: best E={prof.e:.12g} (no tolerance)")
    checks.append(
        ConstraintCheck(
            name="precision", ok=precision_ok,
            detail="; ".join(precision_parts), exhausted=not precision_ok,
        )
    )

    exhausted = next((c for c in checks if not c.ok), None)
    if outcome.truncated and exhausted is None:
        reason = "search_budget_exhausted"
        first = "search_budget"
        message = (
            f"search stopped after {outcome.expansions} state expansions before "
            f"proving feasibility; raise max_expansions/max_steps"
        )
    elif exhausted is None:
        reason = "no_legal_plan"
        first = "plan_search"
        message = "no legal plan found by exhaustive search"
    elif exhausted.name == "add_alignment":
        reason = "alignment_unreachable"
        first = "add_alignment"
        message = (
            "No legal plan: an addition cannot align its two inputs to the same "
            "level and scale using the available one-way down and scale rules. "
            f"First exhausted constraint: add_alignment (blocking add {blocking_add})."
        )
    elif exhausted.name == "output_level_floor":
        reason = "level_floor_exhausted"
        first = "output_level_floor"
        message = (
            "No legal plan: the required output level floor cannot be reached "
            "because level-down is one-way and the rule chain ends too early."
        )
    else:
        reason = "precision_exceeded"
        first = "precision"
        message = (
            "No precision-feasible plan: even the best found propagation/transform "
            "profile exceeds the published error tolerance at one or more outputs. "
            "The first exhausted constraint is precision; see per_output for the "
            "tightest bound and the gap."
        )

    return FailureReport(
        reason=reason,
        message=message,
        first_exhausted=first,
        checks=checks,
        per_output=per_output,
        best_effort_plan=best_plan,
        search_truncated=outcome.truncated,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def precheck(request: PrecheckRequest | dict[str, Any]) -> PrecheckResult:
    """Run the precision precheck for ``request``.

    Accepts a :class:`PrecheckRequest` or a plain JSON-compatible mapping.
    Structural problems are reported as infeasible results.
    """
    req = request if isinstance(request, PrecheckRequest) else PrecheckRequest.from_dict(request)

    errors = validate_request(req)
    if errors:
        checks = [
            ConstraintCheck(name="request_validation", ok=False, detail=e, exhausted=True)
            for e in errors
        ]
        failure = FailureReport(
            reason="invalid_request",
            message="Request failed structural validation: " + " | ".join(errors),
            first_exhausted="request_validation",
            checks=checks,
        )
        return PrecheckResult(feasible=False, failure=failure, expansions=0)

    outcome = run_search(req)

    if outcome.goal is not None:
        plan = compile_plan(req, outcome.goal)
        if plan.validation_errors:
            failure = FailureReport(
                reason="internal_validation_failure",
                message="generated plan failed independent validation: "
                + " | ".join(plan.validation_errors),
                first_exhausted="plan_validator",
                checks=[
                    ConstraintCheck(
                        name="plan_validator", ok=False,
                        detail="; ".join(plan.validation_errors), exhausted=True,
                    )
                ],
            )
            return PrecheckResult(
                feasible=False, plan=plan, failure=failure,
                expansions=outcome.expansions,
            )
        return PrecheckResult(
            feasible=True, plan=plan, failure=None,
            expansions=outcome.expansions,
        )

    failure = _diagnose(req, outcome)
    return PrecheckResult(
        feasible=False, plan=None, failure=failure,
        expansions=outcome.expansions,
    )
