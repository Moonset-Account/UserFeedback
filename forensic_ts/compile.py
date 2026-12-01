"""Compile a forensic batch candidate into the integer STP and solve it.

A *candidate* is ``(channel source, channel destination, copy tool)``.  The
tool's two retention rules decide which session variable each destination
field observation is anchored to; source-media observations always anchor to
the file's original field variable ``x|<file>|<field>``; media outside the
channel use :attr:`Batch.extra_links` (default: source field).

The compilation eliminates the per-medium fixed clock offsets exactly: for a
medium with offset ``d in [p, q]`` and observations ``j`` with rounding windows
``[L_j, U_j]`` on anchors ``a_j``, a common offset exists iff

    L_i - a_i <= U_j - a_j      for all i, j   (pairwise difference edges)
    L_j - q <= a_j <= U_j - p                   (unary anchor bounds)

which is a pure difference-constraint network solved by :mod:`forensic_ts.stp`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import (
    Anchor,
    Batch,
    CopyTool,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RuleKind,
)
from .rounding import RoundingSpec
from .stp import DifferenceGraph, Edge, STPResult


# ----------------------------------------------------------------- naming

def source_var(file_id: str, fld: Field) -> str:
    return f"x|{file_id}|{fld.value}"


def start_var(file_id: str) -> str:
    return f"s|{file_id}"


def end_var(file_id: str) -> str:
    return f"e|{file_id}"


def anchor_variable(file_id: str, fld: Field, anchor: Anchor) -> str:
    if anchor is Anchor.SOURCE_FIELD:
        return source_var(file_id, fld)
    if anchor is Anchor.TRANSFER_START:
        return start_var(file_id)
    if anchor is Anchor.TRANSFER_END:
        return end_var(file_id)
    raise AssertionError(anchor)  # pragma: no cover


def build_links(
    batch: Batch,
    source_id: str,
    dest_id: str,
    tool: CopyTool,
) -> Dict[str, Dict[Field, Anchor]]:
    """Resolve the anchor linkage for every medium/field of a candidate."""
    rule_to_anchor = {
        RuleKind.PRESERVE: Anchor.SOURCE_FIELD,
        RuleKind.TRANSFER_START: Anchor.TRANSFER_START,
        RuleKind.TRANSFER_END: Anchor.TRANSFER_END,
    }
    links: Dict[str, Dict[Field, Anchor]] = {m.id: {} for m in batch.media}
    for fld in Field:
        links[source_id][fld] = Anchor.SOURCE_FIELD
        links[dest_id][fld] = rule_to_anchor[tool.rule_for(fld)]
    for mid, extra in batch.extra_links.items():
        for fld, anchor in extra.items():
            links[mid][fld] = anchor
    for mid, per_field in links.items():
        for fld in Field:
            per_field.setdefault(fld, Anchor.SOURCE_FIELD)
    return links


# ----------------------------------------------------------------- results


@dataclass
class Witness:
    """One concrete integer-second satisfying assignment."""

    offsets: Dict[str, int]
    starts: Dict[str, int]
    ends: Dict[str, int]
    anchor_values: Dict[str, int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "offsets_seconds": dict(sorted(self.offsets.items())),
            "transfer_start_seconds": dict(sorted(self.starts.items())),
            "transfer_end_seconds": dict(sorted(self.ends.items())),
            "anchor_values_seconds": dict(sorted(self.anchor_values.items())),
        }


@dataclass
class Explanation:
    """A feasible ``(channel, tool)`` explanation of the whole batch."""

    channel: Tuple[str, str]
    tool_id: str
    tool: CopyTool
    session_start: Interval
    session_end: Interval
    outer_range: Interval
    witness: Witness
    variable_bounds: Dict[str, Tuple[int, int]]
    verified: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": list(self.channel),
            "tool": self.tool.to_dict(),
            "session_start": self.session_start.as_tuple(),
            "session_end": self.session_end.as_tuple(),
            "outer_range": self.outer_range.as_tuple(),
            "witness": self.witness.to_dict(),
            "verified": self.verified,
        }


@dataclass
class InfeasibleCandidate:
    channel: Tuple[str, str]
    tool_id: str
    reason: str  # "negative_cycle" | "invalid_observation"
    bad_observations: List[Observation] = field(default_factory=list)
    model: Optional["CompiledModel"] = None
    result: Optional[STPResult] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": list(self.channel),
            "tool_id": self.tool_id,
            "reason": self.reason,
            "bad_observations": [o.ref().to_dict() for o in self.bad_observations],
        }


CandidateOutcome = Optional[Explanation]  # see evaluate_candidate return below


# ----------------------------------------------------------------- compilation


@dataclass
class ObsConstraint:
    obs: Observation
    medium: MediumProfile
    spec: RoundingSpec
    window: Tuple[int, int]
    anchor_name: str


@dataclass
class CompiledModel:
    batch: Batch
    channel: Tuple[str, str]
    tool: CopyTool
    links: Dict[str, Dict[Field, Anchor]]
    graph: DifferenceGraph
    obs_constraints: List[ObsConstraint]
    medium_groups: Dict[str, List[ObsConstraint]]
    structural_edges: List[Edge]
    bad_observations: List[Observation]
    file_order: List[str]
    add_cross_order: bool
    strict_order: bool
    sequential: bool
    horizon: Interval

    def feasible(self) -> bool:
        if self.bad_observations:
            return False
        return self.graph.is_feasible()


def _origin(kind: str, obs_id: Optional[str] = None, detail: str = "") -> Dict[str, str]:
    return {"kind": kind, "obs": obs_id or "", "detail": detail}


def compile_model(
    batch: Batch,
    channel: Tuple[str, str],
    tool: CopyTool,
    *,
    obs_list: Optional[Sequence[Observation]] = None,
    files: Optional[Sequence[str]] = None,
    add_cross_order: bool = True,
) -> CompiledModel:
    """Compile a candidate into a :class:`CompiledModel`.

    ``obs_list``/``files`` allow per-file checks and core-deletion rebuilds to
    reuse the same compilation path.  ``add_cross_order=False`` drops the
    manifest completion-order (and optional sequential) edges while retaining
    the per-file ``start <= end`` edges.
    """
    source_id, dest_id = channel
    if source_id != dest_id:
        pass
    links = build_links(batch, source_id, dest_id, tool)
    file_order = list(files) if files is not None else list(batch.files)

    if obs_list is None:
        obs_list = [o for o in batch.observations if o.value is not None]
    else:
        obs_list = [o for o in obs_list if o.value is not None]

    # Collect variable names first so node ids are stable.
    var_names: List[str] = []
    seen_names: set[str] = set()

    def register(name: str) -> str:
        if name not in seen_names:
            seen_names.add(name)
            var_names.append(name)
        return name

    for fid in file_order:
        register(start_var(fid))
        register(end_var(fid))
    for obs in obs_list:
        anchor = links[obs.medium][obs.field]
        register(anchor_variable(obs.file, obs.field, anchor))

    graph = DifferenceGraph(var_names)
    media_by_id = batch.media_by_id

    obs_constraints: List[ObsConstraint] = []
    bad: List[Observation] = []
    groups: Dict[str, List[ObsConstraint]] = {}

    for obs in obs_list:
        medium = media_by_id[obs.medium]
        spec = medium.rounding(obs.field)
        window = spec.inverse_window(obs.value)  # type: ignore[arg-type]
        if window is None:
            bad.append(obs)
            continue
        anchor = links[obs.medium][obs.field]
        name = anchor_variable(obs.file, obs.field, anchor)
        oc = ObsConstraint(obs=obs, medium=medium, spec=spec, window=window, anchor_name=name)
        obs_constraints.append(oc)
        groups.setdefault(obs.medium, []).append(oc)

    # Observation-derived edges: eliminate the shared medium offset.
    for mid, ocs in groups.items():
        medium = media_by_id[mid]
        p, q = medium.offset.lo, medium.offset.hi
        for oc in ocs:
            L, U = oc.window
            tag = _origin(
                "observation_unary",
                oc.obs.obs_id,
                f"window=[{L},{U}] offset=[{p},{q}] anchor={oc.anchor_name}",
            )
            # Anchor unary interval implied by this one reading + offset range.
            graph.add_unary(oc.anchor_name, L - q, U - p, tag=tag)
        for i, oi in enumerate(ocs):
            Li = oi.window[0]
            for j, oj in enumerate(ocs):
                Uj = oj.window[1]
                # Common-offset condition L_i - a_i <= U_j - a_j  <=>
                # a_j - a_i <= U_j - L_i.  add_diff(x, y, c) encodes x-y<=c,
                # so x = a_j and y = a_i (edge a_i -> a_j with weight U_j-L_i).
                graph.add_diff(
                    oj.anchor_name,
                    oi.anchor_name,
                    Uj - Li,
                    tag=_origin(
                        "observation_pair",
                        f"{oi.obs.obs_id}|{oj.obs.obs_id}",
                        f"{oi.obs.obs_id} lower vs {oj.obs.obs_id} upper",
                    ),
                )

    structural_edges: List[Edge] = []

    # Per-file transfer interval sanity: s_f <= e_f, i.e. s_f - e_f <= 0.
    # add_diff(x, y, c) adds the edge y -> x carrying x - y <= c.
    for fid in file_order:
        edge = graph.add_diff(
            start_var(fid),  # x = s
            end_var(fid),  # y = e
            0,
            tag={"kind": "structural", "constraint_id": f"duration:{fid}",
                 "detail": f"transfer start<=end for {fid}"},
        )
        structural_edges.append(edge)

    if add_cross_order and len(file_order) >= 2:
        c = -1 if batch.strict_completion_order else 0
        cid_kind = "strict_completion_order" if batch.strict_completion_order else "completion_order"
        for i in range(len(file_order) - 1):
            f_prev = file_order[i]
            f_next = file_order[i + 1]
            # e_prev - e_next <= c  (manifest completion order)
            edge = graph.add_diff(
                end_var(f_prev),
                end_var(f_next),
                c,
                tag={
                    "kind": "structural",
                    "constraint_id": f"{cid_kind}:{f_prev}>{f_next}",
                    "detail": f"completion order: {f_prev} completes before {f_next} "
                              f"(bound {c})",
                },
            )
            structural_edges.append(edge)
            if batch.sequential_channel:
                # e_prev <= s_next  (non-overlapping sequential channel)
                edge2 = graph.add_diff(
                    end_var(f_prev),
                    start_var(f_next),
                    0,
                    tag={
                        "kind": "structural",
                        "constraint_id": f"sequential:{f_prev}>{f_next}",
                        "detail": f"sequential channel: {f_prev} ends before {f_next} starts",
                    },
                )
                structural_edges.append(edge2)

    # Finite witness-domain horizon.  Without it, variables that no observation
    # anchors directly (e.g. transfer ends under a preserve-only tool) would
    # have unbounded upper bounds and an INF-valued canonical witness.  The
    # default envelope is derived from the evidence itself; callers may pass
    # an explicit Batch.horizon.
    horizon = batch.horizon
    if horizon is None:
        if obs_constraints:
            h_lo = min(oc.window[0] - oc.medium.offset.hi for oc in obs_constraints)
            h_hi = max(oc.window[1] - oc.medium.offset.lo for oc in obs_constraints)
            margin = batch.horizon_margin
            horizon = Interval(h_lo - margin, h_hi + margin)
        else:
            horizon = Interval(-10**9, 10**9)
    for name in list(graph._index):  # noqa: SLF001 - same package
        if name == "<ZERO>":
            continue
        graph.add_unary(
            name, horizon.lo, horizon.hi,
            tag={"kind": "horizon", "constraint_id": "global_horizon",
                 "detail": f"global integer domain {horizon}"},
        )

    return CompiledModel(
        batch=batch,
        channel=channel,
        tool=tool,
        links=links,
        graph=graph,
        obs_constraints=obs_constraints,
        medium_groups=groups,
        structural_edges=structural_edges,
        bad_observations=bad,
        file_order=file_order,
        add_cross_order=add_cross_order,
        strict_order=batch.strict_completion_order,
        sequential=batch.sequential_channel,
        horizon=horizon,
    )


# ----------------------------------------------------------------- evaluation


def _binary_max(predicate, lo: int, hi: int) -> int:
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _binary_min(predicate, lo: int, hi: int) -> int:
    best = hi
    while lo <= hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            best = mid
            hi = mid - 1
        else:
            lo = mid + 1
    return best


def evaluate_candidate(
    batch: Batch,
    channel: Tuple[str, str],
    tool: CopyTool,
    *,
    obs_list: Optional[Sequence[Observation]] = None,
    files: Optional[Sequence[str]] = None,
) -> Tuple[Optional[Explanation], Optional[InfeasibleCandidate]]:
    """Evaluate one candidate.  Exactly one of explanation/infeasible is set."""
    model = compile_model(batch, channel, tool, obs_list=obs_list, files=files)
    if model.bad_observations:
        info = InfeasibleCandidate(
            channel=channel,
            tool_id=tool.id,
            reason="invalid_observation",
            bad_observations=list(model.bad_observations),
            model=model,
        )
        return None, info

    result = model.graph.floyd_warshall()
    if not result.feasible:
        info = InfeasibleCandidate(
            channel=channel,
            tool_id=tool.id,
            reason="negative_cycle",
            model=model,
            result=result,
        )
        return None, info

    return _build_explanation(batch, model, result), None


def is_candidate_feasible(
    batch: Batch,
    channel: Tuple[str, str],
    tool: CopyTool,
    *,
    obs_list: Optional[Sequence[Observation]] = None,
    files: Optional[Sequence[str]] = None,
    add_cross_order: bool = True,
) -> bool:
    """Fast boolean feasibility used by unsat-core extraction."""
    model = compile_model(
        batch, channel, tool,
        obs_list=obs_list, files=files, add_cross_order=add_cross_order,
    )
    return model.feasible()


def _build_witness(batch: Batch, model: CompiledModel, result: STPResult) -> Witness:
    # Lower-tight potentials give a finite, evidence-near integer assignment
    # (the horizon guarantees every node has a finite path to Z).
    assignment = result.lower_tight_assignment()
    starts = {fid: assignment[start_var(fid)] for fid in model.file_order}
    ends = {fid: assignment[end_var(fid)] for fid in model.file_order}
    anchor_values: Dict[str, int] = {}
    for name, value in assignment.items():
        if name == "<ZERO>":
            continue
        if name.startswith("x|") or name.startswith("s|") or name.startswith("e|"):
            anchor_values[name] = value

    offsets: Dict[str, int] = {}
    for mid, ocs in model.medium_groups.items():
        medium = batch.media_by_id[mid]
        p, q = medium.offset.lo, medium.offset.hi
        d = p
        for oc in ocs:
            d = max(d, oc.window[0] - assignment[oc.anchor_name])
        upper = q
        for oc in ocs:
            upper = min(upper, oc.window[1] - assignment[oc.anchor_name])
        # The difference-network encoding guarantees a common offset.
        if d > upper:  # pragma: no cover - defensive
            raise RuntimeError(
                f"offset recovery failed for medium {mid}: d={d} > upper={upper} "
                f"(network was reported feasible)"
            )
        offsets[mid] = d
    return Witness(offsets=offsets, starts=starts, ends=ends, anchor_values=anchor_values)


def _build_explanation(
    batch: Batch, model: CompiledModel, result: STPResult
) -> Explanation:
    graph = model.graph
    order_files = model.file_order

    bounds: Dict[str, Tuple[int, int]] = {}
    for name in graph._index:  # noqa: SLF001 - same package
        if name == "<ZERO>":
            continue
        bounds[name] = result.bounds(graph.node(name))

    lb_start = {fid: bounds[start_var(fid)][0] for fid in order_files}
    ub_start = {fid: bounds[start_var(fid)][1] for fid in order_files}
    lb_end = {fid: bounds[end_var(fid)][0] for fid in order_files}
    ub_end = {fid: bounds[end_var(fid)][1] for fid in order_files}

    # Session start B = min_f s_f : exact tight feasible range via queries.
    b_lo = min(lb_start.values())
    b_hi_search = max(ub_start.values())

    def start_predicate(t: int) -> bool:
        extra = [
            Edge(src=graph.node(start_var(fid)), dst=graph.zero, weight=-t)
            for fid in order_files
        ]
        return graph.is_feasible(extra)

    b_hi = _binary_max(start_predicate, b_lo, b_hi_search)

    # Session end X = max_f e_f.
    x_hi = max(ub_end.values())
    x_lo_search = min(lb_end.values())

    def end_predicate(t: int) -> bool:
        extra = [
            Edge(src=graph.zero, dst=graph.node(end_var(fid)), weight=t)
            for fid in order_files
        ]
        return graph.is_feasible(extra)

    x_lo = _binary_min(end_predicate, x_lo_search, x_hi)

    witness = _build_witness(batch, model, result)
    return Explanation(
        channel=model.channel,
        tool_id=model.tool.id,
        tool=model.tool,
        session_start=Interval(b_lo, b_hi),
        session_end=Interval(x_lo, x_hi),
        outer_range=Interval(b_lo, x_hi),
        witness=witness,
        variable_bounds=bounds,
        verified=False,
    )


# ----------------------------------------------------------------- verification


def verify_explanation(batch: Batch, explanation: Explanation) -> List[str]:
    """Independently re-check every observation against a concrete explanation.

    Returns a list of violation strings (empty list means the witness explains
    every non-missing observation, respects offset intervals and ordering).
    """
    source_id, dest_id = explanation.channel
    links = build_links(batch, source_id, dest_id, explanation.tool)
    w = explanation.witness
    violations: List[str] = []

    for medium in batch.media:
        d = w.offsets.get(medium.id)
        if d is None:
            # A medium with no observations needs no offset witness.
            continue
        if not medium.offset.contains(d):
            violations.append(
                f"offset for medium {medium.id}={d} outside interval {medium.offset}"
            )

    for obs in batch.observations:
        if obs.value is None:
            continue
        anchor = links[obs.medium][obs.field]
        name = anchor_variable(obs.file, obs.field, anchor)
        if anchor is Anchor.SOURCE_FIELD:
            true_time = w.anchor_values.get(name)
        elif anchor is Anchor.TRANSFER_START:
            true_time = w.starts.get(obs.file)
        else:
            true_time = w.ends.get(obs.file)
        if true_time is None:
            violations.append(f"{obs.obs_id}: witness lacks anchor {name}")
            continue
        d = w.offsets.get(obs.medium)
        if d is None:
            violations.append(f"{obs.obs_id}: witness lacks offset for {obs.medium}")
            continue
        spec = batch.media_by_id[obs.medium].rounding(obs.field)
        produced = spec.round_value(true_time + d)
        if produced != obs.value:
            window = spec.inverse_window(obs.value)
            violations.append(
                f"{obs.obs_id}: anchor={name} true={true_time} offset={d} "
                f"local={true_time + d} -> rounded {produced}, observed {obs.value} "
                f"(inverse window {window}, policy {spec.describe()})"
            )

    for fid in batch.files:
        s = w.starts.get(fid)
        e = w.ends.get(fid)
        if s is None or e is None:
            violations.append(f"file {fid}: witness missing transfer times")
        elif s > e:
            violations.append(f"file {fid}: transfer start {s} after end {e}")

    if batch.require_completion_order and len(batch.files) >= 2:
        for i in range(len(batch.files) - 1):
            f_prev, f_next = batch.files[i], batch.files[i + 1]
            ep = w.ends[f_prev]
            en = w.ends[f_next]
            if batch.strict_completion_order:
                if not ep + 1 <= en:
                    violations.append(
                        f"strict completion order violated: {f_prev} end={ep} "
                        f"not at least 1s before {f_next} end={en}"
                    )
            elif ep > en:
                violations.append(
                    f"completion order violated: {f_prev} end={ep} > {f_next} end={en}"
                )
            if batch.sequential_channel and w.ends[f_prev] > w.starts[f_next]:
                violations.append(
                    f"sequential channel violated: {f_prev} end={w.ends[f_prev]} "
                    f"> {f_next} start={w.starts[f_next]}"
                )
    return violations
