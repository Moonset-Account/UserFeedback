"""Execute a solved decision tree against a build runner.

The solver produces a *policy tree*; :class:`Orchestrator` walks it at run
time:

1. At a :class:`~pipeorch.solver.DecisionNode` it takes the node's fixed
   batch (both slots' cases are already determined together) and issues the
   slot builds -- optionally concurrently via a thread pool.
2. It collects the per-slot :class:`BuildStatus` (success / failure / lost),
   assembles the :class:`~pipeorch.model.Observation` and follows the matching
   child edge.
3. Timing is accounted with the same cold/hot affinity model used by the
   solver, so an :class:`ExecutionRecord` can be compared directly with the
   static replay traces.

The library ships :class:`SyntheticRunner`, a deterministic local runner that
answers from the outcome matrix and can inject one visible loss at a chosen
``(round, slot)``.  Real pipelines supply their own runner (CI API calls,
local build commands, ...).  The library itself never runs builds or touches
the network.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .cost import time_round
from .matrix import build_outcome_matrix
from .model import BuildConfig, BuildStatus, Instance, Observation
from .solver import DecisionNode, Diagnosis, LeafNode, SolveResult, Node


@dataclass(frozen=True)
class BuildContext:
    round_index: int
    slot: int
    batch: tuple[str | None, ...]


class BuildRunner(Protocol):
    def run(self, config: BuildConfig, ctx: BuildContext) -> BuildStatus:
        """Execute one build and return its observed status."""
        ...


@dataclass(frozen=True)
class SlotExecution:
    slot: int
    config_id: str
    image: str
    start_mode: str  # "cold" | "hot"
    start_cost: float
    build_time: float
    duration: float
    status: BuildStatus
    round_start_offset: float = 0.0
    round_end_offset: float = 0.0


@dataclass(frozen=True)
class RoundExecution:
    round_index: int
    batch: tuple[str | None, ...]
    slots: tuple[SlotExecution, ...]
    observation: Observation
    round_duration: float
    cumulative_start: float
    cumulative_end: float


@dataclass
class ExecutionRecord:
    scenario_id: str | None
    rounds: tuple[RoundExecution, ...]
    total_time: float
    diagnosis: Diagnosis
    calls: tuple[tuple[int, int, str, BuildStatus], ...] = field(default_factory=tuple)

    def observation_sequence(self) -> tuple[Observation, ...]:
        return tuple(r.observation for r in self.rounds)

    def batch_sequence(self) -> tuple[tuple[str | None, ...], ...]:
        return tuple(r.batch for r in self.rounds)


class SyntheticRunner:
    """Deterministic runner backed by the instance outcome matrix.

    Parameters
    ----------
    scenario_id:
        The true active scenario (``normal`` or a condition id).
    loss:
        Optional ``(round_index, slot)`` at which the single allowed result
        loss is injected.  A predicate ``(round, slot, config_id) -> bool`` is
        also accepted.
    """

    def __init__(
        self,
        instance: Instance,
        scenario_id: str,
        loss: tuple[int, int] | Callable[[int, int, str], bool] | None = None,
    ):
        if scenario_id not in instance.scenario_ids:
            raise KeyError(f"unknown scenario {scenario_id!r}")
        self.instance = instance
        self.scenario_id = scenario_id
        self.matrix = build_outcome_matrix(instance)
        if loss is None:
            self._loss_pred: Callable[[int, int, str], bool] = lambda r, s, c: False
        elif callable(loss):
            self._loss_pred = loss
        else:
            target = tuple(loss)
            self._loss_pred = lambda r, s, c, t=target: (r, s) == t
        self.calls: list[tuple[int, int, str, BuildStatus]] = []
        self.losses_injected: list[tuple[int, int, str]] = []

    def run(self, config: BuildConfig, ctx: BuildContext) -> BuildStatus:
        truth = (
            BuildStatus.FAILURE
            if self.matrix.fails(self.scenario_id, config.id)
            else BuildStatus.SUCCESS
        )
        if self._loss_pred(ctx.round_index, ctx.slot, config.id):
            status = BuildStatus.LOST
            self.losses_injected.append((ctx.round_index, ctx.slot, config.id))
        else:
            status = truth
        self.calls.append((ctx.round_index, ctx.slot, config.id, status))
        return status


class Orchestrator:
    """Drive a solved tree with a :class:`BuildRunner`."""

    def __init__(self, result: SolveResult, runner: BuildRunner, *, concurrent: bool = False):
        self.result = result
        self.instance = result.instance
        self.runner = runner
        self.concurrent = concurrent

    def _run_slot(self, cid: str, round_index: int, slot: int, batch) -> BuildStatus:
        cfg = self.instance.config(cid)
        ctx = BuildContext(round_index=round_index, slot=slot, batch=batch)
        return self.runner.run(cfg, ctx)

    def run(self) -> ExecutionRecord:
        node: Node = self.result.tree
        if node is None:
            raise RuntimeError(
                "cannot execute an infeasible SolveResult (no tree was found "
                "within the round/slot budget)"
            )
        last_images: tuple[str | None, ...] = (None,) * self.instance.slots
        cumulative = 0.0
        round_records: list[RoundExecution] = []
        all_calls: list[tuple[int, int, str, BuildStatus]] = []

        while isinstance(node, DecisionNode):
            timing = time_round(
                self.instance, node.batch, last_images, round_index=node.round_index
            )

            statuses: list[BuildStatus | None] = [None] * self.instance.slots
            occupied = [
                (j, cid) for j, cid in enumerate(node.batch) if cid is not None
            ]
            if self.concurrent and len(occupied) > 1:
                with ThreadPoolExecutor(max_workers=self.instance.slots) as pool:
                    futures = {
                        pool.submit(self._run_slot, cid, node.round_index, j, node.batch): j
                        for j, cid in occupied
                    }
                    for fut, j in futures.items():
                        statuses[j] = fut.result()
            else:
                for j, cid in occupied:
                    statuses[j] = self._run_slot(cid, node.round_index, j, node.batch)

            observation = Observation(statuses)
            child = node.children.get(observation)
            if child is None:
                raise RuntimeError(
                    f"tree has no child for observation {observation!r} at round "
                    f"{node.round_index} batch={node.batch}; the solver/verifier "
                    "should have enumerated this edge"
                )

            slot_execs: list[SlotExecution] = []
            for st in timing.slots:
                if st.config_id is None:
                    continue
                status = statuses[st.slot]
                assert status is not None
                slot_execs.append(
                    SlotExecution(
                        slot=st.slot,
                        config_id=st.config_id,
                        image=st.image or "",
                        start_mode=("cold" if st.cold else "hot"),
                        start_cost=st.start_cost,
                        build_time=st.build_time,
                        duration=st.duration,
                        status=status,
                    )
                )

            round_records.append(
                RoundExecution(
                    round_index=node.round_index,
                    batch=node.batch,
                    slots=tuple(slot_execs),
                    observation=observation,
                    round_duration=timing.duration,
                    cumulative_start=cumulative,
                    cumulative_end=cumulative + timing.duration,
                )
            )
            cumulative += timing.duration
            last_images = timing.last_images
            node = child

        if not isinstance(node, LeafNode):  # pragma: no cover - exhaustive union
            raise RuntimeError("solved tree did not terminate at a leaf")

        calls = tuple(getattr(self.runner, "calls", ()))
        scenario_id = getattr(self.runner, "scenario_id", None)
        return ExecutionRecord(
            scenario_id=scenario_id,
            rounds=tuple(round_records),
            total_time=cumulative,
            diagnosis=node.diagnosis,
            calls=calls,
        )


def run_synthetic(
    result: SolveResult,
    scenario_id: str,
    loss: tuple[int, int] | None = None,
    *,
    concurrent: bool = False,
) -> tuple[ExecutionRecord, SyntheticRunner]:
    """Convenience: execute ``result`` under a synthetic scenario/loss plan."""
    runner = SyntheticRunner(result.instance, scenario_id, loss=loss)
    record = Orchestrator(result, runner, concurrent=concurrent).run()
    return record, runner
