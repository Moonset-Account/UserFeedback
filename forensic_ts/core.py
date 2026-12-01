"""Minimal unsatisfiable observation cores and root-cause classification.

When a candidate ``(channel, tool)`` is infeasible, :func:`build_conflict_report`

1. extracts an inclusion-minimal set of observations that cannot hold together
   (deletion-based core extraction over the exact STP engine);
2. classifies the contradiction as either

   * ``reversal`` — the observation-derived time windows, even after full
     rounding/offset slack, force a structural order (transfer duration,
     manifest completion order, or sequential channel) backwards; or
   * ``rounding`` — the contradiction lives inside the rounding-window /
     shared-offset / preservation network itself (quantisation bucket or
     clock-offset alignment failure); or
   * ``mixed`` — both families are present.

Every numeric claim in :class:`ConflictFinding` comes from an actual shortest
path computation on the compiled integer network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .compile import (
    CompiledModel,
    InfeasibleCandidate,
    compile_model,
    is_candidate_feasible,
)
from .model import Batch, Observation


# ----------------------------------------------------------------- reports


@dataclass
class ConflictFinding:
    kind: str
    message: str
    constraint_id: Optional[str] = None
    forced_gap_seconds: Optional[int] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "constraint_id": self.constraint_id,
            "message": self.message,
            "forced_gap_seconds": self.forced_gap_seconds,
            "evidence": self.evidence,
        }


@dataclass
class ConflictReport:
    channel: tuple[str, str]
    tool_id: str
    kind: str  # "reversal" | "rounding" | "mixed"
    core: List[Observation]
    findings: List[ConflictFinding]
    relaxation: Dict[str, Any] = field(default_factory=dict)
    each_file_explainable: Optional[bool] = None

    @property
    def core_ids(self) -> List[str]:
        return [o.obs_id for o in self.core]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": list(self.channel),
            "tool_id": self.tool_id,
            "kind": self.kind,
            "core": [o.ref().to_dict() for o in self.core],
            "core_ids": self.core_ids,
            "findings": [f.to_dict() for f in self.findings],
            "relaxation": self.relaxation,
            "each_file_explainable": self.each_file_explainable,
        }

    def render(self) -> str:
        lines = [
            f"冲突报告  channel={self.channel[0]}->{self.channel[1]}  tool={self.tool_id}  "
            f"分类={self.kind}",
            f"不可同时成立的观测核心（{len(self.core)} 条）:",
        ]
        for o in self.core:
            lines.append(f"  - {o.obs_id} = {o.value}")
        for f in self.findings:
            gap = f"，强制倒序差距 ≥ {f.forced_gap_seconds} 秒" if f.forced_gap_seconds else ""
            lines.append(f"  [{f.kind}] {f.message}{gap}")
        return "\n".join(lines)


# ----------------------------------------------------------------- core


def minimal_observation_core(
    batch: Batch,
    channel: tuple[str, str],
    tool,
    obs_list: Sequence[Observation],
) -> List[Observation]:
    """Return an inclusion-minimal unsat subset of ``obs_list``.

    Structural ordering constraints stay active throughout; only observations
    are removed.  Single-pass deletion yields a minimal core (removing any
    remaining core observation restores feasibility).
    """
    kept: List[Observation] = list(obs_list)
    i = 0
    while i < len(kept):
        trial = kept[:i] + kept[i + 1 :]
        if trial and not is_candidate_feasible(batch, channel, tool, obs_list=trial):
            kept = trial
        else:
            i += 1
    return kept


def _structural_cid(edge_tag: Any) -> str:
    if isinstance(edge_tag, dict):
        return str(edge_tag.get("constraint_id", "structural"))
    return "structural"


def _edge_detail(edge_tag: Any) -> str:
    if isinstance(edge_tag, dict):
        return str(edge_tag.get("detail", ""))
    return ""


# ----------------------------------------------------------------- classify


def _is_structural(edge) -> bool:
    return isinstance(edge.tag, dict) and edge.tag.get("kind") == "structural"


def _is_evidence_edge(edge) -> bool:
    return isinstance(edge.tag, dict) and edge.tag.get("kind") in (
        "observation_unary",
        "observation_pair",
    )


def _classify_core(batch: Batch, channel: tuple[str, str], tool, core_obs: List[Observation]):
    core_model: CompiledModel = compile_model(batch, channel, tool, obs_list=core_obs)
    graph = core_model.graph

    findings: List[ConflictFinding] = []
    relaxation: Dict[str, Any] = {}

    # Evidence-derived network only: rounding windows, eliminated shared offset
    # constraints and tool equality links (no structural order, no horizon).
    obs_result = graph.floyd_without(lambda e: not _is_evidence_edge(e))
    obs_only_feasible = obs_result.feasible
    relaxation["evidence_network_feasible"] = obs_only_feasible

    # Evidence + per-file start<=end duration edges.
    def _is_cross_order(e) -> bool:
        if not _is_structural(e):
            return False
        cid = _structural_cid(e.tag)
        return not cid.startswith("duration:")

    base_result = graph.floyd_without(_is_cross_order)
    relaxation["evidence_plus_duration_feasible"] = base_result.feasible

    # Per structural edge: test whether the observation network already forces
    # the reverse relation.  Edge se is Y(=src) -> X(=dst) encoding
    # x_X - x_Y <= weight.  The shortest X->Y path in the observation network
    # bounds x_Y - x_X; the closed cycle weight is D[X][Y] + weight.  A
    # negative value is an exact forced reversal gap in integer seconds.
    reversal_findings: List[ConflictFinding] = []
    edge_relax: Dict[str, bool] = {}
    for se in core_model.structural_edges:
        cid = _structural_cid(se.tag)
        restored = graph.feasible_without(lambda e, target=se: e is target)
        edge_relax[cid] = restored

        if obs_only_feasible:
            d_reverse = obs_result.dist[se.dst][se.src]
            if d_reverse < 10**29:
                cycle_total = d_reverse + se.weight
                if cycle_total < 0:
                    gap = -cycle_total
                    kind, human = _describe_structural_conflict(
                        cid, _edge_detail(se.tag), gap, se.weight
                    )
                    reversal_findings.append(
                        ConflictFinding(
                            kind=kind,
                            message=human,
                            constraint_id=cid,
                            forced_gap_seconds=gap,
                            evidence={
                                "edge_weight": se.weight,
                                "reverse_path_bound": d_reverse,
                                "cycle_weight": cycle_total,
                                "removing_this_edge_restores_feasible": restored,
                            },
                        )
                    )
    relaxation["removing_structural_edge_restores_feasible"] = edge_relax

    has_reversal = bool(reversal_findings)

    # Contradiction inside the rounding/offset/preservation network itself.
    rounding_findings: List[ConflictFinding] = []
    if not obs_only_feasible:
        cycle = obs_result.negative_cycle or core_model.graph.floyd_warshall().negative_cycle or []
        cycle_summary = []
        for e in cycle:
            tag = e.tag if isinstance(e.tag, dict) else {}
            cycle_summary.append(
                {
                    "edge": f"node{e.src}->node{e.dst}",
                    "weight": e.weight,
                    "origin_kind": tag.get("kind", ""),
                    "observation": tag.get("obs", ""),
                    "detail": tag.get("detail", ""),
                }
            )
        obs_desc = [
            {
                "id": o.obs_id,
                "value": o.value,
                "medium": o.medium,
                "field": o.field.value,
                "rounding": batch.media_by_id[o.medium].rounding(o.field).describe(),
                "offset_interval": batch.media_by_id[o.medium].offset.as_tuple(),
            }
            for o in core_obs
        ]
        rounding_findings.append(
            ConflictFinding(
                kind="rounding_network",
                message=(
                    "观测的取整窗口、固定时钟偏移区间与工具保留关系在整数秒域内"
                    "无法同时满足（观测约束网络自身含负环）；矛盾属于分辨率舍入/"
                    "时钟对齐，而非清单顺序倒序。"
                ),
                evidence={"negative_cycle": cycle_summary, "observations": obs_desc},
            )
        )

    findings.extend(reversal_findings)
    findings.extend(rounding_findings)

    if has_reversal and rounding_findings:
        kind = "mixed"
    elif has_reversal:
        kind = "reversal"
    else:
        kind = "rounding"
    return kind, findings, relaxation


def _describe_structural_conflict(cid: str, detail: str, gap: Optional[int], weight: int):
    if cid.startswith("duration:"):
        fid = cid.split(":", 1)[1]
        msg = (
            f"文件 {fid} 的传输起止时刻被观测窗口强制为 start > end"
            f"（至少倒置 {gap} 秒），属于真实时间倒序，超出任何分辨率舍入余量。"
        )
        return "transfer_interval_reversal", msg
    if cid.startswith("strict_completion_order:"):
        pair = cid.split(":", 1)[1]
        msg = (
            f"移交清单严格完成顺序 {pair} 被时间戳窗口否定：后完成项的时刻被强制早于"
            f"前完成项至少 {gap} 秒；舍入窗口与偏移区间已按最大余量计入，仍无法吸收。"
        )
        return "completion_reversal", msg
    if cid.startswith("completion_order:"):
        pair = cid.split(":", 1)[1]
        msg = (
            f"移交清单完成顺序 {pair} 被时间戳窗口强制倒序：清单靠前文件的完成时刻"
            f"至少比靠后文件晚 {gap} 秒。该差距已超过两介质分辨率舍入与时钟偏移的"
            f"全部允许余量，是真实时间倒序而非取整假象。"
        )
        return "completion_reversal", msg
    if cid.startswith("sequential:"):
        pair = cid.split(":", 1)[1]
        msg = (
            f"同一通道串行交接约束 {pair}（前一文件结束 <= 后一文件开始）被观测强制"
            f"违反，交错/重叠程度至少 {gap} 秒。"
        )
        return "channel_interleaving_reversal", msg
    return "order_conflict", f"结构约束 {cid} 与观测矛盾（cycle gap={gap}, weight={weight}）"


# ----------------------------------------------------------------- entry


def build_conflict_report(batch: Batch, outcome: InfeasibleCandidate) -> ConflictReport:
    """Build the full conflict report for an infeasible candidate outcome."""
    channel = outcome.channel
    tool = outcome.model.tool if outcome.model is not None else None
    tool_id = outcome.tool_id

    if outcome.reason == "invalid_observation":
        core = list(outcome.bad_observations)
        findings = [
            ConflictFinding(
                kind="invalid_observed_value",
                message=(
                    f"观测 {o.obs_id} 的显示值 {o.value} 不可能由介质 "
                    f"{o.medium} 的 {batch.media_by_id[o.medium].rounding(o.field).describe()} "
                    f" 产生（不在该取整策略的网格上）。"
                ),
                constraint_id=None,
                evidence={
                    "rounding": batch.media_by_id[o.medium].rounding(o.field).describe(),
                    "value": o.value,
                },
            )
            for o in core
        ]
        return ConflictReport(
            channel=channel,
            tool_id=tool_id,
            kind="rounding",
            core=core,
            findings=findings,
            relaxation={"invalid_observation": True},
        )

    assert outcome.model is not None and tool is not None
    active_obs = [oc.obs for oc in outcome.model.obs_constraints]
    core_obs = minimal_observation_core(batch, channel, tool, active_obs)

    kind, findings, relaxation = _classify_core(batch, channel, tool, core_obs)

    return ConflictReport(
        channel=channel,
        tool_id=tool_id,
        kind=kind,
        core=core_obs,
        findings=findings,
        relaxation=relaxation,
    )
