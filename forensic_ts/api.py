"""Public API for the forensic timestamp reconciliation library.

Typical usage::

    from forensic_ts import Batch, MediumProfile, RoundingSpec, RoundingMode, ...
    from forensic_ts import solve_batch, diagnose, check_file

    result = solve_batch(batch)
    if result.consistent:
        for expl in result.explanations:
            print(expl.tool_id, expl.session_start, expl.session_end, expl.witness)
    else:
        report = diagnose(batch, batch.channel[0], batch.channel[1], batch.tools[0])
        print(report.render())
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

from .compile import (
    Explanation,
    InfeasibleCandidate,
    evaluate_candidate,
    verify_explanation,
)
from .core import ConflictReport, build_conflict_report
from .model import Batch, CopyTool


@dataclass
class FileCandidate:
    channel: tuple[str, str]
    tool_id: str
    feasible: bool
    explanation: Optional[Explanation] = None
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": list(self.channel),
            "tool_id": self.tool_id,
            "feasible": self.feasible,
            "reason": self.reason,
            "explanation": self.explanation.to_dict() if self.explanation else None,
        }


@dataclass
class FileReport:
    file: str
    candidates: List[FileCandidate] = field(default_factory=list)

    @property
    def explainable(self) -> bool:
        """True if at least one candidate explains this file alone."""
        return any(c.feasible for c in self.candidates)

    @property
    def feasible_tools(self) -> List[str]:
        seen: List[str] = []
        for c in self.candidates:
            if c.feasible and c.tool_id not in seen:
                seen.append(c.tool_id)
        return seen


@dataclass
class BatchResult:
    batch: Batch
    explanations: List[Explanation]
    diagnoses: List[ConflictReport] = field(default_factory=list)
    file_reports: Dict[str, FileReport] = field(default_factory=dict)

    @property
    def consistent(self) -> bool:
        return bool(self.explanations)

    @property
    def best(self) -> Optional[Explanation]:
        """First verified explanation, else the first explanation."""
        for expl in self.explanations:
            if expl.verified:
                return expl
        return self.explanations[0] if self.explanations else None

    def feasible_tool_ids(self) -> List[str]:
        seen: List[str] = []
        for e in self.explanations:
            if e.tool_id not in seen:
                seen.append(e.tool_id)
        return seen

    def to_dict(self) -> Dict[str, Any]:
        return {
            "consistent": self.consistent,
            "feasible_candidates": [e.to_dict() for e in self.explanations],
            "conflicts": [d.to_dict() for d in self.diagnoses],
            "per_file": {fid: {"explainable": r.explainable,
                               "candidates": [c.to_dict() for c in r.candidates]}
                         for fid, r in self.file_reports.items()},
        }

    def summary(self) -> str:
        lines: List[str] = []
        if self.consistent:
            lines.append(
                f"结论：整批可由同一次复制解释，共 {len(self.explanations)} 个可行"
                f"（通道, 工具）候选，工具集合 = {self.feasible_tool_ids()}"
            )
            for e in self.explanations:
                lines.append(
                    f"  - {e.channel[0]}->{e.channel[1]} tool={e.tool_id} "
                    f"会话起点范围{e.session_start} 终点范围{e.session_end} "
                    f"总跨度{e.outer_range} verified={e.verified}"
                )
                w = e.witness
                lines.append(
                    f"    整数秒见证: offsets={w.offsets} "
                    f"starts={w.starts} ends={w.ends}"
                )
        else:
            lines.append("结论：不存在能共同解释整批观测的（通道, 工具）候选。")
            for d in self.diagnoses:
                lines.append(d.render())
        if self.file_reports:
            lines.append("逐文件单独解释性:")
            for fid, rep in self.file_reports.items():
                lines.append(f"  - {fid}: {'可单独解释' if rep.explainable else '单独亦无解'}")
        return "\n".join(lines)


# ----------------------------------------------------------------- helpers


def resolve_tool(batch: Batch, tool: Union[CopyTool, str]) -> CopyTool:
    if isinstance(tool, CopyTool):
        return tool
    candidates = batch.candidate_tools()
    for t in candidates:
        if t.id == tool:
            return t
    raise KeyError(f"unknown tool {tool!r}; available: {[t.id for t in candidates]}")


def resolve_channel(batch: Batch, channel: Optional[tuple[str, str]]) -> tuple[str, str]:
    if channel is not None:
        return channel
    if batch.channel is not None:
        return batch.channel
    channels = batch.candidate_channels()
    if not channels:
        raise ValueError("batch has no media pair to use as channel")
    return channels[0]


# ----------------------------------------------------------------- main API


def solve_batch(
    batch: Batch,
    *,
    diagnose_infeasible: bool = True,
    check_files: bool = True,
    verify_witnesses: bool = True,
) -> BatchResult:
    """Solve every candidate channel/tool and return the joint verdict.

    When the batch is jointly inconsistent, :attr:`BatchResult.diagnoses`
    carries a :class:`ConflictReport` per infeasible candidate (each with a
    minimal unsat observation core and rounding/reversal classification).
    """
    explanations: List[Explanation] = []
    infeasible_outcomes: List[InfeasibleCandidate] = []

    for channel in batch.candidate_channels():
        for tool in batch.candidate_tools():
            expl, infeas = evaluate_candidate(batch, channel, tool)
            if expl is not None:
                if verify_witnesses:
                    violations = verify_explanation(batch, expl)
                    expl.verified = not violations
                    if violations:  # pragma: no cover - engine invariant
                        raise RuntimeError(
                            "internal error: generated witness failed verification:\n"
                            + "\n".join(violations)
                        )
                explanations.append(expl)
            elif infeas is not None:
                infeasible_outcomes.append(infeas)

    diagnoses: List[ConflictReport] = []
    if diagnose_infeasible and not explanations:
        for outcome in infeasible_outcomes:
            diagnoses.append(build_conflict_report(batch, outcome))

    file_reports: Dict[str, FileReport] = {}
    if check_files:
        for fid in batch.files:
            file_reports[fid] = check_file(batch, fid)

    return BatchResult(
        batch=batch,
        explanations=explanations,
        diagnoses=diagnoses,
        file_reports=file_reports,
    )


def diagnose(
    batch: Batch,
    channel: Optional[tuple[str, str]] = None,
    tool: Union[CopyTool, str, None] = None,
) -> Optional[ConflictReport]:
    """Diagnose one asserted candidate.

    Returns ``None`` when the candidate is feasible (use
    :func:`evaluate_candidate` / :func:`solve_batch` for its explanation);
    otherwise returns the minimal conflicting observation set with
    rounding-vs-reversal classification.
    """
    ch = resolve_channel(batch, channel)
    if tool is None:
        tool = batch.candidate_tools()[0]
    tool_obj = resolve_tool(batch, tool)
    _expl, infeas = evaluate_candidate(batch, ch, tool_obj)
    if infeas is None:
        return None
    return build_conflict_report(batch, infeas)


def check_file(
    batch: Batch,
    file_id: str,
    *,
    channel: Optional[tuple[str, str]] = None,
    tool: Union[CopyTool, str, None] = None,
) -> FileReport:
    """Check whether one file's observations are explainable on their own.

    Unlike :func:`solve_batch`, cross-file manifest ordering is absent and the
    shared medium offset may be chosen independently for this file.  With
    ``channel``/``tool`` given, only that candidate is checked.
    """
    if file_id not in batch.files:
        raise KeyError(f"unknown file {file_id!r}")
    obs_subset = [o for o in batch.observations if o.file == file_id]

    if channel is not None or tool is not None:
        channels = [resolve_channel(batch, channel)]
        tools = [resolve_tool(batch, tool if tool is not None else batch.candidate_tools()[0])]
    else:
        channels = batch.candidate_channels()
        tools = batch.candidate_tools()

    report = FileReport(file=file_id)
    for ch in channels:
        for t in tools:
            expl, infeas = evaluate_candidate(
                batch, ch, t, obs_list=obs_subset, files=[file_id]
            )
            if expl is not None:
                violations = verify_explanation(_single_file_view(batch, file_id), expl)
                expl.verified = not violations
                report.candidates.append(
                    FileCandidate(ch, t.id, True, explanation=expl)
                )
            else:
                report.candidates.append(
                    FileCandidate(
                        ch, t.id, False,
                        reason=infeas.reason if infeas else "unknown",
                    )
                )
    return report


def _single_file_view(batch: Batch, file_id: str) -> Batch:
    """A batch view containing only one file (for witness verification)."""
    return Batch(
        media=batch.media,
        files=[file_id],
        observations=[o for o in batch.observations if o.file == file_id],
        tools=batch.tools,
        channel=batch.channel,
        extra_links=batch.extra_links,
        require_completion_order=batch.require_completion_order,
        strict_completion_order=batch.strict_completion_order,
        sequential_channel=batch.sequential_channel,
    )
