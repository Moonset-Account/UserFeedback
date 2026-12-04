"""Public result objects and human-readable reporting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .chain import TreeChoice, render_parenthesization
from .memory import MemoryTable
from .model import Layout, PlanRequest


@dataclass(frozen=True)
class StepInfo:
    """One segment of the executable schedule (a copy or a multiplication)."""

    order: int  # 1-based execution order (equals the memory segment number)
    kind: str  # "copy" | "mul"
    step_id: str
    title: str
    interval: Optional[Tuple[int, int]]
    split: Optional[int]
    kernel_id: Optional[str]
    macs: int
    copy_elements: int
    workspace: int
    reads: Tuple[str, ...]
    born_buffer_ids: Tuple[str, ...]
    output_buffer: Optional[str]
    # Layouts actually presented to the kernel for a mul step.
    a_layout: Optional[Layout] = None
    b_layout: Optional[Layout] = None
    out_layout: Optional[Layout] = None
    # For copy steps: source layout -> destination layout.
    source_layout: Optional[Layout] = None
    dest_layout: Optional[Layout] = None
    copied_side: Optional[str] = None  # "left" | "right" for node copies
    peak_in_segment: int = 0
    live_after: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order": self.order,
            "kind": self.kind,
            "step_id": self.step_id,
            "title": self.title,
            "interval": list(self.interval) if self.interval else None,
            "split": self.split,
            "kernel_id": self.kernel_id,
            "macs": self.macs,
            "copy_elements": self.copy_elements,
            "workspace": self.workspace,
            "reads": list(self.reads),
            "born_buffer_ids": list(self.born_buffer_ids),
            "output_buffer": self.output_buffer,
            "a_layout": self.a_layout.value if self.a_layout else None,
            "b_layout": self.b_layout.value if self.b_layout else None,
            "out_layout": self.out_layout.value if self.out_layout else None,
            "source_layout": self.source_layout.value if self.source_layout else None,
            "dest_layout": self.dest_layout.value if self.dest_layout else None,
            "copied_side": self.copied_side,
            "peak_in_segment": self.peak_in_segment,
            "live_after": self.live_after,
        }


@dataclass(frozen=True)
class Plan:
    """A complete, concrete plan: parenthesization, steps, memory table."""

    request: PlanRequest
    choice: TreeChoice
    parenthesization: str
    labels: Tuple[str, ...]
    steps: Tuple[StepInfo, ...]
    memory_table: MemoryTable
    total_macs: int
    total_copy_elements: int
    cost: float
    peak_memory: int
    feasible: bool
    candidate_key: str
    execution_sequence: Tuple[str, ...] = field(default=())

    @property
    def memory_cap(self) -> Optional[int]:
        return self.request.memory_cap

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parenthesization": self.parenthesization,
            "labels": list(self.labels),
            "execution_sequence": list(self.execution_sequence),
            "total_macs": self.total_macs,
            "total_copy_elements": self.total_copy_elements,
            "cost": self.cost,
            "peak_memory": self.peak_memory,
            "memory_cap": self.memory_cap,
            "feasible": self.feasible,
            "candidate_key": self.candidate_key,
            "steps": [s.to_dict() for s in self.steps],
            "memory_table": self.memory_table.to_dict(),
        }

    def render(self) -> str:
        return render_plan(self)


@dataclass(frozen=True)
class PlanResult:
    """Outcome of :func:`matrix_chain_planner.planner.find_plan`."""

    status: str  # "optimal" | "infeasible"
    plan: Optional[Plan]
    evaluated: int
    feasible_count: int
    candidates_truncated: bool
    min_peak_all: Optional[int]
    min_cost_all: Optional[float]
    diagnostics: str

    def require(self) -> Plan:
        if self.plan is None:
            raise NoFeasiblePlanError(self.diagnostics, self)
        return self.plan

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "evaluated": self.evaluated,
            "feasible_count": self.feasible_count,
            "candidates_truncated": self.candidates_truncated,
            "min_peak_all": self.min_peak_all,
            "min_cost_all": self.min_cost_all,
            "diagnostics": self.diagnostics,
            "plan": self.plan.to_dict() if self.plan else None,
        }


class NoFeasiblePlanError(RuntimeError):
    """Raised when no enumerated plan fits the memory cap."""

    def __init__(self, message: str, result: Optional[PlanResult] = None):
        super().__init__(message)
        self.result = result


# ---------------------------------------------------------------------------
# Text report
# ---------------------------------------------------------------------------

def _layout_token(layout: Optional[Layout]) -> str:
    return layout.value if layout is not None else "-"


def render_plan(plan: Plan) -> str:
    req = plan.request
    lines: List[str] = []
    cap = "unlimited" if plan.memory_cap is None else str(plan.memory_cap)
    lines.append("=" * 78)
    lines.append("MATRIX CHAIN PLAN")
    lines.append("=" * 78)
    lines.append(f"chain            : {plan.parenthesization}")
    lines.append(f"dimension sequence: {list(req.dims)}")
    lines.append(f"memory cap       : {cap} elements")
    lines.append(
        f"totals           : macs={plan.total_macs}, "
        f"copied_elements={plan.total_copy_elements}, cost={plan.cost:g}"
    )
    lines.append(
        f"peak memory      : {plan.peak_memory} elements "
        f"({'FEASIBLE' if plan.feasible else 'OVER CAP'})"
    )
    lines.append("")
    lines.append("Execution order (segments):")
    lines.append(
        f"{'#':>2} {'seg':>3} {'kind':<4} {'step':<22} "
        f"{'kernel':<10} {'A/B/C':<9} {'macs':>7} {'copy':>7} {'ws':>5} "
        f"{'peak':>7} {'live':>7}"
    )
    for s in plan.steps:
        if s.kind == "mul":
            layouts = f"{_layout_token(s.a_layout)}/{_layout_token(s.b_layout)}/{_layout_token(s.out_layout)}"
            kernel = s.kernel_id or "-"
            copy = s.copy_elements
        else:
            layouts = f"{_layout_token(s.source_layout)}->{_layout_token(s.dest_layout)}"
            kernel = "-"
            copy = s.copy_elements
        lines.append(
            f"{s.order:>2} {s.order:>3} {s.kind:<4} {s.step_id:<22} "
            f"{kernel:<10} {layouts:<9} {s.macs:>7} {copy:>7} {s.workspace:>5} "
            f"{s.peak_in_segment:>7} {s.live_after:>7}"
        )
    lines.append("")
    lines.append("Buffer birth/death table (segment-by-segment recomputation):")
    lines.append(
        f"{'seg':>3} {'kind':<5} {'title':<34} {'born':<28} {'died':<28} "
        f"{'ws':>5} {'live':>7} {'peak':>7}"
    )
    for seg in plan.memory_table.segments:
        born = ",".join(f"{e.buffer_id}:{e.size}({e.role[0]})" for e in seg.born) or "-"
        died = ",".join(f"{d.buffer_id}:{d.size}@d{d.death_segment}" for d in seg.died) or "-"
        title = seg.title[:33]
        lines.append(
            f"{seg.segment:>3} {seg.kind:<5} {title:<34} {born:<28} {died:<28} "
            f"{seg.workspace:>5} {seg.live_after:>7} {seg.peak_in_segment:>7}"
        )
    lines.append("")
    lines.append("Buffer lifecycles:")
    for b in plan.memory_table.lifecycle:
        lines.append(
            f"  {b.buffer_id:<12} size={b.size:<6} role={b.role:<6} "
            f"born_seg={b.born_segment:<2} death_seg={b.death_segment:<2} "
            f"read_segs={list(b.read_segments)}"
        )
    lines.append("=" * 78)
    return "\n".join(lines)
