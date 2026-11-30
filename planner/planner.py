"""Public planning API.

Typical usage::

    from planner import Problem, StepSpec, WeightSpec, WeightRef, solve_problem

    problem = Problem.build(weights=[...], steps=[...], node_memory=(64, 64),
                            link_time=2)
    result = solve_problem(problem)
    assert result.feasible
    result.replay.assert_valid()
    print(result.makespan, result.timeline_text())
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from .engine import Engine, Segment, Transfer
from .model import (
    MAX_HORIZON,
    FusionSpec,
    Problem,
    StepSpec,
    WeightRef,
    WeightSpec,
)
from .replay import Replay, replay


@dataclass
class PlanResult:
    """Outcome of :func:`solve_problem`."""

    feasible: bool
    makespan: Optional[int]
    segments: List[Segment]
    transfers: List[Transfer]
    replay: Optional[Replay]
    nodes_explored: int
    horizon: int

    def timeline_text(self) -> str:
        """Human-readable per-slot replay of compute and link occupancy."""
        if not self.feasible:
            return f"no legal trajectory within horizon {self.horizon}"
        lines = [f"makespan={self.makespan} (horizon={self.horizon})"]
        for nm in self.replay.node_memory:  # type: ignore[union-attr]
            lines.append(
                f"node{nm.node} memory peak={nm.peak}/{nm.cap} at slot {nm.peak_slot} "
                f"levels={nm.level[: (self.makespan or 0) + 1]}"
            )
        for usage in self.replay.slot_usage:  # type: ignore[union-attr]
            for seg in usage.segments:
                lines.append(
                    f"slot t={seg.start:>2}..{seg.finish:<2} node{seg.node}.slot{seg.slot} "
                    f"compute {seg.activity_id} ws={seg.workspace}"
                )
        for tr in self.replay.link_usage.transfers:  # type: ignore[union-attr]
            lines.append(
                f"slot t={tr.start:>2}..{tr.finish:<2} link "
                f"{tr.source}->{tr.target} {tr.kind}:{tr.label} size={tr.size}"
            )
        return "\n".join(lines)


def solve_problem(problem: Problem) -> PlanResult:
    """Find the earliest-finishing legal trajectory via exhaustive search.

    The returned :class:`PlanResult` always carries an independently built
    :class:`~planner.replay.Replay`; ``replay.assert_valid()`` is the
    end-to-end legality guarantee.  When no trajectory fits the horizon,
    ``feasible`` is ``False`` and ``makespan`` is ``None``.
    """
    engine = Engine(problem)
    raw = engine.solve()
    if raw is None:
        return PlanResult(
            feasible=False,
            makespan=None,
            segments=[],
            transfers=[],
            replay=None,
            nodes_explored=engine.nodes_explored,
            horizon=problem.horizon,
        )
    segments: List[Segment] = raw["segments"]
    transfers: List[Transfer] = raw["transfers"]
    rp = replay(problem, segments, transfers)
    return PlanResult(
        feasible=rp.feasible,
        makespan=raw["makespan"],
        segments=segments,
        transfers=transfers,
        replay=rp,
        nodes_explored=raw["nodes_explored"],
        horizon=problem.horizon,
    )


def greedy_problem(problem: Problem) -> PlanResult:
    """Deterministic greedy baseline (used by the counterexample tests)."""
    engine = Engine(problem)
    raw = engine.greedy()
    if raw is None:
        return PlanResult(
            feasible=False,
            makespan=None,
            segments=[],
            transfers=[],
            replay=None,
            nodes_explored=engine.nodes_explored,
            horizon=problem.horizon,
        )
    rp = replay(problem, raw["segments"], raw["transfers"])
    return PlanResult(
        feasible=rp.feasible,
        makespan=raw["makespan"],
        segments=raw["segments"],
        transfers=raw["transfers"],
        replay=rp,
        nodes_explored=raw["nodes_explored"],
        horizon=problem.horizon,
    )


__all__ = [
    "FusionSpec",
    "PlanResult",
    "Problem",
    "StepSpec",
    "WeightRef",
    "WeightSpec",
    "MAX_HORIZON",
    "solve_problem",
    "greedy_problem",
]
