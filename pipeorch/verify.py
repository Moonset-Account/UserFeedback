"""Replay every leaf path of a solved tree against the true scenario matrix.

For each scenario (normal + each candidate condition) the verifier walks the
policy tree once for every legal loss history:

* no loss at all;
* exactly one lost result at each occupied slot of each reached round, with
  the loss branch only explored on paths that have not already lost.

At every decision node the batch is taken from the tree (the tree fixes both
slots before any result is observed), truthful statuses come from the outcome
matrix, and round timing is independently recomputed by :mod:`pipeorch.cost`
with the slot-affinity state carried along the path.

Each resulting trace records the full batch/observation/timing sequence and
the leaf diagnosis.  The report fails if:

* the tree has no edge for an observation that can actually occur;
* a path exceeds the round budget or schedules a forbidden/unknown config;
* a path contains more than one lost result;
* a leaf's committed diagnosis does not contain the true scenario;
* the independently replayed worst-case time disagrees with the solver's
  reported optimum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .cost import time_round
from .model import BuildStatus, Instance, Observation
from .solver import LeafNode, SolveResult, Node


@dataclass(frozen=True)
class RoundTrace:
    round_index: int
    batch: tuple[str | None, ...]
    observation: Observation
    round_duration: float
    slot_durations: tuple[float, ...]
    last_images_after: tuple[str | None, ...]
    loss_positions: tuple[int, ...]


@dataclass(frozen=True)
class LeafTrace:
    trace_id: int
    scenario_id: str
    loss_round: int | None
    loss_slot: int | None
    rounds: tuple[RoundTrace, ...]
    total_time: float
    leaf_depth: int
    label: str
    diagnosed_scenarios: tuple[str, ...]
    label_ok: bool
    errors: tuple[str, ...]

    @property
    def had_loss(self) -> bool:
        return self.loss_round is not None


@dataclass
class ReplayReport:
    ok: bool
    trace_count: int
    loss_trace_count: int
    distinct_leaves_reached: int
    worst_time_replayed: float
    solver_worst_time: float
    time_matches: bool
    traces: tuple[LeafTrace, ...]
    mismatches: tuple[str, ...]
    leaf_paths: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def summary(self) -> str:
        lines = [
            f"replay {'PASSED' if self.ok else 'FAILED'}: "
            f"{self.trace_count} realization traces "
            f"({self.loss_trace_count} with one loss), "
            f"{self.distinct_leaves_reached} distinct leaves",
            f"worst time replayed={self.worst_time_replayed:g}s "
            f"vs solver optimum={self.solver_worst_time:g}s "
            f"({'match' if self.time_matches else 'MISMATCH'})",
        ]
        for m in self.mismatches:
            lines.append(f"  MISMATCH: {m}")
        return "\n".join(lines)


def _truth_observation(instance: Instance, scenario_id: str, batch) -> Observation:
    from .matrix import build_outcome_matrix

    matrix = build_outcome_matrix(instance)
    entries: list[BuildStatus | None] = []
    for cid in batch:
        if cid is None:
            entries.append(None)
        else:
            entries.append(matrix.observation(scenario_id, cid))
    return Observation(entries)


def replay(result: SolveResult, *, time_tol: float = 1e-9) -> ReplayReport:
    """Enumerate and check every leaf path of ``result.tree``."""
    instance = result.instance
    mismatches: list[str] = []
    traces: list[LeafTrace] = []
    leaf_nodes: set[int] = set()
    leaf_path_records: dict[str, dict[str, Any]] = {}
    trace_id = 0

    if not result.feasible or result.tree is None:
        mismatches.append(
            "solver found no identifying tree within the round/slot budget "
            f"(identify={result.identify_mode}, "
            f"rounds={instance.max_rounds}, slots={instance.slots})"
        )
        return ReplayReport(
            ok=False,
            trace_count=0,
            loss_trace_count=0,
            distinct_leaves_reached=0,
            worst_time_replayed=0.0,
            solver_worst_time=float("inf"),
            time_matches=False,
            traces=(),
            mismatches=tuple(mismatches),
            leaf_paths=(),
        )

    def walk(
        node: Node,
        scenario_id: str,
        loss_used: bool,
        loss_identity: tuple[int, int] | None,
        last_images: tuple[str | None, ...],
        rounds: list[RoundTrace],
        total_time: float,
    ) -> None:
        nonlocal trace_id
        if isinstance(node, LeafNode):
            leaf_nodes.add(id(node))
            ok_label = scenario_id in node.diagnosis.scenario_ids
            errors: list[str] = []
            if not ok_label:
                errors.append(
                    f"leaf {node.diagnosis.label_id!r} does not contain true scenario "
                    f"{scenario_id!r}"
                )
            if len(rounds) > instance.max_rounds:
                errors.append(f"path uses {len(rounds)} rounds > max {instance.max_rounds}")
            loss_count = sum(
                1 for r in rounds for e in r.observation if e is BuildStatus.LOST
            )
            if loss_count > 1:
                errors.append(f"path contains {loss_count} lost results")
            trace = LeafTrace(
                trace_id=trace_id,
                scenario_id=scenario_id,
                loss_round=loss_identity[0] if loss_identity else None,
                loss_slot=loss_identity[1] if loss_identity else None,
                rounds=tuple(rounds),
                total_time=total_time,
                leaf_depth=node.depth,
                label=node.diagnosis.label_id,
                diagnosed_scenarios=node.diagnosis.scenario_ids,
                label_ok=ok_label and not errors,
                errors=tuple(errors),
            )
            trace_id += 1
            traces.append(trace)
            if errors:
                mismatches.extend(
                    f"trace#{trace.trace_id} scenario={scenario_id}: {e}" for e in errors
                )
            path_key = " | ".join(
                f"R{r.round_index}:{','.join('-' if c is None else c for c in r.batch)}"
                f"=>[{'-'.join('-' if e is None else e.value for e in r.observation)}]"
                for r in rounds
            )
            rec = leaf_path_records.get(path_key)
            if rec is None:
                leaf_path_records[path_key] = {
                    "path": path_key,
                    "label": node.diagnosis.label_id,
                    "diagnosed_scenarios": list(node.diagnosis.scenario_ids),
                    "depth": node.depth,
                    "worst_trace_time": total_time,
                    "scenarios": {scenario_id},
                    "with_loss": loss_identity is not None,
                }
            else:
                rec["scenarios"].add(scenario_id)
                rec["worst_trace_time"] = max(rec["worst_trace_time"], total_time)
                rec["with_loss"] = rec["with_loss"] or loss_identity is not None
            return

        # Decision node: the batch is fixed for this node regardless of the
        # observations that led here.
        batch = node.batch
        if node.round_index != len(rounds):
            mismatches.append(
                f"node round_index={node.round_index} but path depth={len(rounds)}"
            )
        try:
            timing = time_round(instance, batch, last_images, round_index=node.round_index)
        except Exception as exc:  # defensive: report rather than crash the audit
            mismatches.append(f"timing failed at round {node.round_index}: {exc}")
            return

        truth = _truth_observation(instance, scenario_id, batch)

        # Build the list of (observation, new_loss_used, loss_identity)
        # realizations for THIS node.
        realizations: list[tuple[Observation, bool, tuple[int, int] | None]] = [
            (truth, loss_used, loss_identity)
        ]
        if not loss_used:
            for j, cid in enumerate(batch):
                if cid is None:
                    continue
                entries = list(truth)
                entries[j] = BuildStatus.LOST
                lost_obs = Observation(entries)
                realizations.append(
                    (lost_obs, True, (node.round_index, j))
                )

        for obs, new_loss_used, new_loss_id in realizations:
            child = node.children.get(obs)
            if child is None:
                mismatches.append(
                    f"tree missing edge for observation {_fmt_obs(obs)} at round "
                    f"{node.round_index} batch={batch} scenario={scenario_id}"
                )
                continue
            slot_durations = tuple(s.duration for s in timing.slots if s.config_id is not None)
            round_trace = RoundTrace(
                round_index=node.round_index,
                batch=batch,
                observation=obs,
                round_duration=timing.duration,
                slot_durations=slot_durations,
                last_images_after=timing.last_images,
                loss_positions=obs.lost_positions,
            )
            walk(
                child,
                scenario_id,
                new_loss_used,
                new_loss_id,
                timing.last_images,
                rounds + [round_trace],
                total_time + timing.duration,
            )

    for sid in instance.scenario_ids:
        walk(
            result.tree,
            sid,
            loss_used=False,
            loss_identity=None,
            last_images=(None,) * instance.slots,
            rounds=[],
            total_time=0.0,
        )

    worst_replayed = max((t.total_time for t in traces), default=0.0)
    solver_time = result.optimal_worst_time if result.feasible else float("inf")
    time_matches = (
        result.feasible
        and abs(worst_replayed - solver_time) <= time_tol * max(1.0, abs(solver_time))
    )
    if not time_matches:
        mismatches.append(
            f"worst time mismatch: replayed={worst_replayed!r} "
            f"solver={solver_time!r}"
        )

    loss_trace_count = sum(1 for t in traces if t.had_loss)
    leaf_paths = tuple(
        {
            "path": rec["path"],
            "label": rec["label"],
            "diagnosed_scenarios": sorted(rec["diagnosed_scenarios"]),
            "depth": rec["depth"],
            "worst_trace_time": rec["worst_trace_time"],
            "scenarios": sorted(rec["scenarios"]),
            "with_loss": rec["with_loss"],
        }
        for rec in sorted(leaf_path_records.values(), key=lambda r: r["path"])
    )

    return ReplayReport(
        ok=not mismatches,
        trace_count=len(traces),
        loss_trace_count=loss_trace_count,
        distinct_leaves_reached=len(leaf_nodes),
        worst_time_replayed=worst_replayed,
        solver_worst_time=solver_time,
        time_matches=time_matches,
        traces=tuple(traces),
        mismatches=tuple(mismatches),
        leaf_paths=leaf_paths,
    )


def _fmt_obs(obs: Observation) -> str:
    return "|".join("-" if e is None else e.value for e in obs)
