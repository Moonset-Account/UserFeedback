"""The solver executor: runs a :class:`~blocksolve.planner.RecomputePlan` on
the exact rational system and records the concrete per-step execution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping

from .errors import PlanExecutionError
from .planner import RecomputePlan, StepTrace, greedy_plan, plan_recomputation
from .rational import Matrix
from .system import BlockSystem, Component, Solution


@dataclass
class StepExecution:
    """A :class:`StepTrace` together with the exact matrix produced."""

    trace: StepTrace
    value: Matrix
    outputs: dict[Component, Fraction] = field(default_factory=dict)

    def output_dict(self) -> dict[str, str]:
        from .rational import fraction_to_string

        return {c.key(): fraction_to_string(v) for c, v in sorted(self.outputs.items())}


@dataclass
class ExecutionResult:
    """Outcome of executing a plan."""

    plan: RecomputePlan
    outputs: dict[Component, Fraction]
    step_executions: tuple[StepExecution, ...]
    final_slots: dict[int, Matrix]
    last_values: dict[int, Matrix]

    def to_solution(self, requested: tuple[Component, ...]) -> Solution:
        return Solution(
            components=dict(self.outputs),
            block_values=dict(self.last_values),
            requested=requested,
        )

    def output_dict(self) -> dict[str, str]:
        from .rational import fraction_to_string

        return {c.key(): fraction_to_string(v) for c, v in sorted(self.outputs.items())}


def execute_plan(
    system: BlockSystem,
    plan: RecomputePlan,
    requests=None,
    *,
    cross_check: bool = True,
) -> ExecutionResult:
    """Execute ``plan`` on ``system`` with exact rational arithmetic.

    Every action is re-validated against the slot contract before arithmetic.
    Requested components are captured the first time their block is solved
    (item-by-item output); later recomputations produce the same exact value
    and may feed subsequent blocks.

    When ``cross_check`` is true (default) the delivered components are compared
    with the unlimited-storage direct solve and any discrepancy raises
    :class:`PlanExecutionError`.
    """
    requested = system.parse_requests(requests if requests is not None else plan.requested_blocks)
    requested_by_block: dict[int, list[Component]] = {}
    for comp in requested:
        requested_by_block.setdefault(comp.block, []).append(comp)

    slots: dict[int, Matrix] = {}
    last_values: dict[int, Matrix] = {}
    outputs: dict[Component, Fraction] = {}
    first_solve: set[int] = set()
    step_executions: list[StepExecution] = []
    step_index = 0

    for action in plan.actions:
        b = action.block
        if action.kind == "release":
            if b not in slots:
                raise PlanExecutionError(
                    f"plan action release block {b}: block is not resident in a slot"
                )
            del slots[b]
            continue

        if action.kind != "solve":  # pragma: no cover - defensive
            raise PlanExecutionError(f"unknown plan action {action.kind!r}")

        # Re-validate the scheduling contract against the live slot map before
        # any arithmetic (defensive; planners only emit legal sequences).
        missing = [j for j in system.deps[b] if j not in slots]
        if missing:
            raise PlanExecutionError(
                f"cannot execute solve block {b}: depends on {missing} which "
                "are not simultaneously in slots"
            )
        if b in slots:
            raise PlanExecutionError(
                f"cannot execute solve block {b}: it is already resident"
            )
        if len(slots) >= plan.slots:
            raise PlanExecutionError(
                f"cannot execute solve block {b}: {len(slots)} slots occupied, "
                f"limit is {plan.slots} and the result needs a slot"
            )

        trace = plan.steps[step_index] if step_index < len(plan.steps) else None
        if trace is None or trace.executed != b:
            raise PlanExecutionError(
                f"plan/action trace mismatch at solve ordinal {step_index + 1}: "
                f"action block {b}, trace {getattr(trace, 'executed', None)}"
            )
        step_index += 1

        value = system.compute_block(b, slots)
        slots[b] = value
        last_values[b] = value

        step_outputs: dict[Component, Fraction] = {}
        if b not in first_solve:
            for comp in requested_by_block.get(b, []):
                val = value[comp.row][comp.column]
                outputs[comp] = val
                step_outputs[comp] = val
            first_solve.add(b)

        # Cross-check the trace's retained set against the live slot map.
        if tuple(sorted(slots)) != trace.retained:
            raise PlanExecutionError(
                f"step {trace.step} retained mismatch: trace={trace.retained} "
                f"actual={tuple(sorted(slots))}"
            )

        step_executions.append(StepExecution(trace=trace, value=value, outputs=step_outputs))

    if step_index != len(plan.steps):
        raise PlanExecutionError(
            f"executed {step_index} solves but plan declares {len(plan.steps)} steps"
        )

    result = ExecutionResult(
        plan=plan,
        outputs=outputs,
        step_executions=tuple(step_executions),
        final_slots=dict(slots),
        last_values=last_values,
    )

    # Every requested component must have been delivered.
    missing_out = [c for c in requested if c not in outputs]
    if missing_out:
        raise PlanExecutionError(
            f"plan finished without delivering requested components: "
            f"{[c.key() for c in missing_out]}"
        )

    if cross_check:
        direct = system.solve_requested(requested)
        for comp, expected in direct.components.items():
            actual = outputs.get(comp)
            if actual != expected:
                raise PlanExecutionError(
                    f"component {comp.key()} mismatch under slot plan: "
                    f"plan={actual} direct={expected}"
                )

    return result


class SolverExecutor:
    """High-level facade combining the exact solver and the slot planner."""

    def __init__(self, system: BlockSystem) -> None:
        self.system = system

    def plan(
        self,
        requests=None,
        slots: int = 1,
        *,
        method: str = "exact",
        max_states: int = 2_000_000,
    ) -> RecomputePlan:
        if method == "exact":
            return plan_recomputation(self.system, requests, slots, max_states=max_states)
        if method == "greedy":
            return greedy_plan(self.system, requests, slots)
        raise ValueError(f"unknown planning method {method!r}; expected 'exact' or 'greedy'")

    def run(self, plan: RecomputePlan, requests=None, *, cross_check: bool = True) -> ExecutionResult:
        return execute_plan(self.system, plan, requests, cross_check=cross_check)

    def solve(self, requests=None, slots: int | None = None) -> Solution:
        """Compute requested components.

        With ``slots=None`` this uses the unlimited-storage direct block
        backward substitution (each closure block solved once).  With a finite
        ``slots`` value it plans the exact minimum-solve schedule and executes
        it, including any recomputation.
        """
        if slots is None:
            return self.system.solve_requested(requests)
        plan = self.plan(requests, slots)
        result = self.run(plan, requests)
        return result.to_solution(self.system.parse_requests(requests))

    def plan_and_run(
        self, requests=None, slots: int = 1, *, method: str = "exact"
    ) -> tuple[RecomputePlan, ExecutionResult]:
        plan = self.plan(requests, slots, method=method)
        result = self.run(plan, requests)
        return plan, result
