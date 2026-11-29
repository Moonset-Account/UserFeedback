"""Core static audit for structured asynchronous event graphs.

Audit rule (resource release order)
-----------------------------------
A ``destroy`` node for resource ``r`` is only sound when, **in every branch
scenario in which the destroy is reachable**, both hold:

1. Callback safety: every registration on ``r`` that is not forced to run
   after the destroy is protected on *every* path from the registration to
   the destroy by either
   - *confirmed ended*: a matching ``cancel_ack`` that all such paths visit
     (no path bypasses it), or
   - *quiesced*: a cancellation ``barrier`` for ``r`` that all such paths
     cross (no path bypasses it).

   Reachability/happens-before alone is insufficient: on a fork the guard
   may sit on one branch while another branch reaches the destroy directly,
   which leaves a feasible interleaving where the destroy runs first. A bare
   ``cancel_request`` without an ack is *not* sufficient.

2. Parent/child order: every direct child resource of ``r`` has itself a
   sound ``destroy`` that happens-before this destroy (the ordering is
   forced by the graph, not just one of several interleavings).

Conditions split the graph into mutually exclusive scenarios; independent
concurrent branches on *different* resources never interfere because
barriers and registrations are resolved per resource.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .conditions import condition_domains, edge_active, iter_scenarios
from .model import EventGraph, NodeType
from .resolve import ResolvedGraph, resolve


# --------------------------------------------------------------------- reports
@dataclass(frozen=True)
class Guarantee:
    """A provable guarantee for a resource."""

    kind: str
    sources: tuple[str, ...]
    scenarios: tuple[dict[str, str], ...]
    witness: Optional[tuple[str, ...]] = None
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "sources": list(self.sources),
            "scenarios": [dict(s) for s in self.scenarios],
            "witness": list(self.witness) if self.witness else None,
            "note": self.note,
        }


@dataclass(frozen=True)
class MissingGuarantee:
    """A guarantee that could not be proven, tied to its source node(s)."""

    kind: str
    sources: tuple[str, ...]
    scenarios: tuple[dict[str, str], ...]
    detail: str = ""
    pending_requests: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "sources": list(self.sources),
            "scenarios": [dict(s) for s in self.scenarios],
            "detail": self.detail,
            "pending_requests": list(self.pending_requests),
        }


@dataclass
class DestroyAssessment:
    destroy_node: str
    resource: str
    safe: bool
    guarantees: list[Guarantee] = field(default_factory=list)
    missing: list[MissingGuarantee] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "destroy_node": self.destroy_node,
            "resource": self.resource,
            "safe": self.safe,
            "guarantees": [g.as_dict() for g in self.guarantees],
            "missing": [m.as_dict() for m in self.missing],
        }


@dataclass
class ResourceReport:
    resource: str
    created: bool
    creator: Optional[str]
    safe: bool
    destroys: list[DestroyAssessment] = field(default_factory=list)
    guarantees: list[Guarantee] = field(default_factory=list)
    missing: list[MissingGuarantee] = field(default_factory=list)
    children: tuple[str, ...] = ()
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "resource": self.resource,
            "created": self.created,
            "creator": self.creator,
            "safe": self.safe,
            "destroys": [d.as_dict() for d in self.destroys],
            "guarantees": [g.as_dict() for g in self.guarantees],
            "missing": [m.as_dict() for m in self.missing],
            "children": list(self.children),
            "note": self.note,
        }


@dataclass
class AuditReport:
    safe: bool
    resources: dict[str, ResourceReport]
    scenarios: tuple[dict[str, str], ...]

    @property
    def violations(self) -> list[MissingGuarantee]:
        out: list[MissingGuarantee] = []
        for report in self.resources.values():
            out.extend(report.missing)
        return out

    def as_dict(self) -> dict:
        return {
            "safe": self.safe,
            "scenarios": [dict(s) for s in self.scenarios],
            "resources": {
                name: report.as_dict()
                for name, report in self.resources.items()
            },
        }


# ------------------------------------------------------------- scenario views
def _path_avoiding(
    adj: dict[str, list[str]],
    start: str,
    target: str,
    blocked: str,
) -> bool:
    """Whether a path start -> target exists that never visits ``blocked``."""
    seen: set[str] = set()
    stack = [start]
    while stack:
        cur = stack.pop()
        if cur == blocked or cur in seen:
            continue
        if cur == target:
            return True
        seen.add(cur)
        stack.extend(adj[cur])
    return False


def _guards_all_paths(view: _View, start: str, target: str, guard: str) -> bool:
    """True iff every path start -> target inside the scenario visits guard.

    Happens-before (reachability) is not enough on a fork: the guard may lie
    on one branch while another branch reaches the target directly.
    """
    if not view.hb(start, target) or not view.hb(guard, target):
        return False
    return not _path_avoiding(view.active_adj, start, target, guard)


@dataclass
class _View:
    assignment: dict[str, str]
    reachable: set[str]
    closure: dict[str, set[str]]
    active_adj: dict[str, list[str]]
    regs: list  # list[EventNode]
    acks: dict[str, list]  # registration id -> ack nodes
    requests: dict[str, list]  # registration id -> request nodes
    barriers: dict[str, list]  # canonical resource -> barrier nodes
    destroys: list  # list[EventNode]

    def hb(self, earlier: str, later: str) -> bool:
        """Happens-before inside this scenario (both nodes reachable)."""
        if earlier not in self.reachable or later not in self.reachable:
            return False
        return later in self.closure[earlier]


def _build_views(graph: EventGraph, resolved: ResolvedGraph) -> list[_View]:
    domains = condition_domains(graph)
    entries = graph.entries()
    views: list[_View] = []

    for assignment in iter_scenarios(domains):
        active_adj: dict[str, list[str]] = {nid: [] for nid in graph.nodes}
        for edge in graph.edges:
            if edge_active(edge, assignment):
                active_adj[edge.src].append(edge.dst)

        reachable: set[str] = set()
        stack = list(entries)
        while stack:
            nid = stack.pop()
            if nid in reachable:
                continue
            reachable.add(nid)
            stack.extend(active_adj[nid])

        # Restrict the analysis to the reachable subgraph.
        sub_adj = {
            nid: [nxt for nxt in active_adj[nid] if nxt in reachable]
            for nid in reachable
        }

        closure = {nid: set() for nid in reachable}
        for root in reachable:
            seen: set[str] = set()
            work = list(sub_adj[root])
            while work:
                cur = work.pop()
                if cur in seen or cur not in reachable:
                    continue
                seen.add(cur)
                work.extend(sub_adj[cur])
            closure[root] = seen

        regs: list = []
        acks: dict[str, list] = {}
        requests: dict[str, list] = {}
        barriers: dict[str, list] = {}
        destroys: list = []
        for node in graph.nodes.values():
            if node.id not in reachable:
                continue
            if node.type is NodeType.REGISTER:
                regs.append(node)
            elif node.type is NodeType.CANCEL_ACK:
                acks.setdefault(node.registration_id, []).append(node)
            elif node.type is NodeType.CANCEL_REQUEST:
                requests.setdefault(node.registration_id, []).append(node)
            elif node.type is NodeType.BARRIER:
                target = resolved.canonical[node.resource]
                barriers.setdefault(target, []).append(node)
            elif node.type is NodeType.DESTROY:
                destroys.append(node)

        views.append(
            _View(
                assignment=assignment,
                reachable=reachable,
                closure=closure,
                active_adj=sub_adj,
                regs=regs,
                acks=acks,
                requests=requests,
                barriers=barriers,
                destroys=destroys,
            )
        )
    return views


def _path(view: _View, graph: EventGraph, src: str, dst: str) -> tuple[str, ...]:
    """BFS witness path src -> dst restricted to the scenario's active edges."""
    if not view.hb(src, dst):
        return ()
    prev: dict[str, str] = {src: src}
    queue = [src]
    active_adj: dict[str, list[str]] = {nid: [] for nid in graph.nodes}
    for edge in graph.edges:
        if edge_active(edge, view.assignment):
            active_adj[edge.src].append(edge.dst)
    while queue:
        cur = queue.pop(0)
        if cur == dst:
            break
        for nxt in active_adj[cur]:
            if nxt in view.reachable and nxt not in prev:
                prev[nxt] = cur
                queue.append(nxt)
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    return tuple(reversed(path))


# ------------------------------------------------------------- per-destroy
def _assess_destroy(
    destroy_node,
    graph: EventGraph,
    resolved: ResolvedGraph,
    views: list[_View],
) -> DestroyAssessment:
    resource = resolved.canonical[destroy_node.resource]
    creator = resolved.creator[resource]
    guarantees: list[Guarantee] = []
    missing: list[MissingGuarantee] = []

    included = [v for v in views if destroy_node.id in v.reachable]

    # ---- creation must be forced before destruction ----------------------
    bad_order_scenarios = [
        v.assignment
        for v in included
        if not v.hb(creator.id, destroy_node.id)
    ]
    if bad_order_scenarios:
        missing.append(
            MissingGuarantee(
                kind="creation_ordered",
                sources=(destroy_node.id,),
                scenarios=tuple(dict(s) for s in bad_order_scenarios),
                detail=(
                    f"create {creator.id} is not forced before destroy "
                    f"{destroy_node.id} on every reachable path/interleaving"
                ),
            )
        )
    else:
        witness = (
            _path(included[0], graph, creator.id, destroy_node.id)
            if included
            else None
        )
        guarantees.append(
            Guarantee(
                kind="creation_ordered",
                sources=(creator.id,),
                scenarios=tuple(dict(v.assignment) for v in included),
                witness=witness,
                note=f"create {creator.id} happens-before destroy "
                f"{destroy_node.id}",
            )
        )

    # ---- callback safety per registration, per scenario ------------------
    for reg in resolved.registrations.values():
        reg_resource = resolved.canonical[reg.resource]
        if reg_resource != resource:
            continue
        ack_scenarios: list[dict[str, str]] = []
        barrier_scenarios: list[dict[str, str]] = []
        ack_witness: Optional[tuple[str, ...]] = None
        barrier_witness: Optional[tuple[str, ...]] = None
        fail_scenarios: list[dict[str, str]] = []
        pending: set[str] = set()

        for view in included:
            if reg.id not in view.reachable:
                # Registration is not live in this scenario at all.
                continue
            if view.hb(destroy_node.id, reg.id):
                # The destroy is forced before the registration, so the
                # registration is not live relative to this destroy.
                continue
            # From here the registration may precede the destroy, either
            # forced (hb) or via an unordered concurrent interleaving.

            ack_node = next(
                (
                    ack
                    for ack in view.acks.get(reg.registration_id, [])
                    if _guards_all_paths(
                        view, reg.id, destroy_node.id, ack.id
                    )
                ),
                None,
            )
            if ack_node is not None:
                # Every path from the registration to the destroy carries
                # the confirmation: the callback is provably ended.
                ack_scenarios.append(dict(view.assignment))
                if ack_witness is None:
                    ack_witness = _path(
                        view, graph, ack_node.id, destroy_node.id
                    )
                continue

            barrier_node = next(
                (
                    bar
                    for bar in view.barriers.get(resource, [])
                    if _guards_all_paths(
                        view, reg.id, destroy_node.id, bar.id
                    )
                ),
                None,
            )
            if barrier_node is not None:
                # Every path from the registration to the destroy crosses
                # this resource's cancellation barrier.
                barrier_scenarios.append(dict(view.assignment))
                if barrier_witness is None:
                    barrier_witness = _path(
                        view, graph, barrier_node.id, destroy_node.id
                    )
                continue

            fail_scenarios.append(dict(view.assignment))
            for req in view.requests.get(reg.registration_id, []):
                # A request only counts as pending evidence when the
                # registration can precede it and it can precede the
                # destroy in some feasible interleaving.
                if (
                    req.id in view.reachable
                    and not view.hb(req.id, reg.id)
                    and not view.hb(destroy_node.id, req.id)
                ):
                    pending.add(req.id)

        if fail_scenarios:
            detail = (
                f"registration {reg.id} on resource {resource} has neither a "
                "matching cancel_ack nor a crossed resource barrier before "
                f"destroy {destroy_node.id} on every reachable path"
            )
            missing.append(
                MissingGuarantee(
                    kind="callback_live",
                    sources=(reg.id,),
                    scenarios=tuple(fail_scenarios),
                    detail=detail,
                    pending_requests=tuple(sorted(pending)),
                )
            )
        if ack_scenarios:
            guarantees.append(
                Guarantee(
                    kind="callback_confirmed",
                    sources=(reg.id,),
                    scenarios=tuple(ack_scenarios),
                    witness=ack_witness,
                    note=(
                        f"cancel_ack for registration {reg.id} precedes "
                        f"destroy {destroy_node.id}"
                    ),
                )
            )
        if barrier_scenarios:
            guarantees.append(
                Guarantee(
                    kind="callback_quiesced",
                    sources=(reg.id,),
                    scenarios=tuple(barrier_scenarios),
                    witness=barrier_witness,
                    note=(
                        f"barrier for resource {resource} is crossed between "
                        f"registration {reg.id} and destroy {destroy_node.id}"
                    ),
                )
            )

    # ---- parent/child release order --------------------------------------
    for child in resolved.children.get(resource, []):
        ok_scenarios: list[dict[str, str]] = []
        bad_scenarios: list[dict[str, str]] = []
        witness: Optional[tuple[str, ...]] = None
        for view in included:
            child_destroy = next(
                (
                    d
                    for d in view.destroys
                    if resolved.canonical[d.resource] == child
                ),
                None,
            )
            if child_destroy is None:
                bad_scenarios.append(dict(view.assignment))
                continue
            if not view.hb(child_destroy.id, destroy_node.id):
                # Release order must be forced by the graph, not merely one
                # of several feasible interleavings.
                bad_scenarios.append(dict(view.assignment))
                continue
            ok_scenarios.append(dict(view.assignment))
            if witness is None:
                witness = _path(
                    view, graph, child_destroy.id, destroy_node.id
                )
        if bad_scenarios:
            missing.append(
                MissingGuarantee(
                    kind="child_released_first",
                    sources=(child,),
                    scenarios=tuple(bad_scenarios),
                    detail=(
                        f"child resource {child} has no destroy that "
                        f"happens-before parent destroy {destroy_node.id} "
                        "in every reachable scenario"
                    ),
                )
            )
        if ok_scenarios:
            guarantees.append(
                Guarantee(
                    kind="child_released_first",
                    sources=(child,),
                    scenarios=tuple(ok_scenarios),
                    witness=witness,
                    note=(
                        f"child {child} is destroyed before parent destroy "
                        f"{destroy_node.id}"
                    ),
                )
            )

    return DestroyAssessment(
        destroy_node=destroy_node.id,
        resource=resource,
        safe=not missing,
        guarantees=guarantees,
        missing=missing,
    )


# ------------------------------------------------------------------- entry
def audit(graph: EventGraph) -> AuditReport:
    """Statically audit an event graph and return per-resource guarantees."""
    resolved = resolve(graph)
    views = _build_views(graph, resolved)
    scenario_tuple = tuple(dict(v.assignment) for v in views)

    assessments: dict[str, list[DestroyAssessment]] = {}
    for node in graph.nodes.values():
        if node.type is NodeType.DESTROY:
            target = resolved.canonical[node.resource]
            assessments.setdefault(target, []).append(
                _assess_destroy(node, graph, resolved, views)
            )

    reports: dict[str, ResourceReport] = {}
    for resource in resolved.creator:
        node_assessments = assessments.get(resource, [])
        flat_guarantees = _dedupe_guarantees(
            g for a in node_assessments for g in a.guarantees
        )
        flat_missing = _dedupe_missing(
            m for a in node_assessments for m in a.missing
        )
        note = "" if node_assessments else "no destroy node in graph"
        reports[resource] = ResourceReport(
            resource=resource,
            created=True,
            creator=resolved.creator[resource].id,
            safe=True,  # finalized below, after children are known
            destroys=node_assessments,
            guarantees=flat_guarantees,
            missing=flat_missing,
            children=tuple(resolved.children.get(resource, [])),
            note=note,
        )

    def is_safe(resource: str, memo: dict[str, bool]) -> bool:
        if resource in memo:
            return memo[resource]
        report = reports[resource]
        own_ok = all(a.safe for a in report.destroys) and not report.missing
        result = own_ok and all(
            is_safe(child, memo) for child in report.children
        )
        memo[resource] = result
        return result

    memo: dict[str, bool] = {}
    for resource in reports:
        reports[resource].safe = is_safe(resource, memo)

    overall_safe = all(r.safe for r in reports.values())
    return AuditReport(
        safe=overall_safe,
        resources=reports,
        scenarios=scenario_tuple,
    )


def _dedupe_guarantees(items) -> list[Guarantee]:
    seen: set = set()
    out: list[Guarantee] = []
    for item in items:
        key = (
            item.kind,
            item.sources,
            tuple(sorted((k, v) for s in item.scenarios for k, v in s.items())),
            tuple(
                tuple(sorted(scenario.items())) for scenario in item.scenarios
            ),
            item.witness,
        )
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _dedupe_missing(items) -> list[MissingGuarantee]:
    seen: set = set()
    out: list[MissingGuarantee] = []
    for item in items:
        key = (
            item.kind,
            item.sources,
            tuple(
                tuple(sorted(scenario.items())) for scenario in item.scenarios
            ),
            item.detail,
            item.pending_requests,
        )
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out
