"""Independent recomputation / audit of a produced :class:`ExecutionPlan`.

The planner and the auditor share only the codec and the raw run descriptions;
the auditor replays the recorded steps from scratch, rebuilds segment counts
and sizes, and checks every reported byte and temp-space figure.  This is the
"回算" (recompute) entry point promised by the task.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .codec import DEFAULT_CODEC, SegmentCodec
from .model import ExecutionPlan, InitialRun, MergeStep, run_size
from .planner import coerce_runs


@dataclass
class AuditReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    def raise_if_invalid(self) -> None:
        if not self.ok:
            raise AssertionError("plan audit failed:\n  - " + "\n  - ".join(self.errors))


def recompute_plan(
    plan: ExecutionPlan,
    runs: Sequence[InitialRun | Mapping[str, Any]] | None = None,
    codec: SegmentCodec = DEFAULT_CODEC,
    *,
    fan_in: int | None = None,
    temp_peak_bytes: int | None = None,
) -> AuditReport:
    """Re-simulate ``plan`` and verify all accounting figures.

    ``runs`` defaults to the runs embedded in the plan.  Returns an
    :class:`AuditReport` with ``ok`` and a list of concrete mismatches.
    """
    errors: list[str] = []
    checks: dict[str, Any] = {}

    src_runs = coerce_runs(runs if runs is not None else plan.runs)
    if len(src_runs) != len(plan.runs):
        errors.append(
            f"run count mismatch: plan has {len(plan.runs)}, recompute got {len(src_runs)}"
        )
        return AuditReport(False, errors, checks)

    fi = plan.fan_in if fan_in is None else fan_in
    peak_limit = (
        float("inf") if temp_peak_bytes is None else float(temp_peak_bytes)
    )

    # Initial segments.
    counts_by_sid: dict[str, dict[Any, int]] = {}
    size_by_sid: dict[str, int] = {}
    live: dict[str, int] = {}
    total_initial = 0
    expected_final: dict[Any, int] = {}
    for i, run in enumerate(src_runs):
        rid = run.run_id or f"r{i}"
        sid = f"run:{rid}"
        counts = run.normalized_counts()
        size = run_size(run, codec)
        counts_by_sid[sid] = dict(counts)
        size_by_sid[sid] = size
        live[sid] = size
        total_initial += size
        for k, v in counts.items():
            expected_final[k] = expected_final.get(k, 0) + v

    checks["initial_temp_bytes"] = total_initial
    if total_initial != plan.initial_temp_bytes:
        errors.append(
            f"initial_temp_bytes: plan={plan.initial_temp_bytes}, recomputed={total_initial}"
        )
    if total_initial > peak_limit:
        errors.append(
            f"initial usage {total_initial} exceeds peak limit {temp_peak_bytes}"
        )

    if dict(expected_final) != dict(plan.final_counts):
        errors.append("final_counts do not equal additive sum of all run counts")

    total_read = 0
    total_write = 0
    max_peak = total_initial
    seen_outputs: set[str] = set()

    if plan.trivial_single_run:
        # No merge steps: the sole run is emitted as the final result once.
        if len(src_runs) != 1 or plan.steps:
            errors.append("trivial_single_run plan must have exactly one run and no steps")
        only_sid = f"run:{src_runs[0].run_id or 'r0'}"
        expected_final_write = size_by_sid.get(only_sid, 0)
        if plan.total_write_bytes != expected_final_write:
            errors.append(
                f"trivial plan total_write_bytes plan={plan.total_write_bytes} "
                f"recomputed={expected_final_write}"
            )
        total_write = expected_final_write
        if plan.total_bytes != total_read + total_write:
            errors.append("trivial plan total_bytes is not read+write")
        checks.update(
            {
                "total_read_bytes": 0,
                "total_write_bytes": total_write,
                "total_bytes": total_write,
                "peak_temp_bytes": max_peak,
                "steps_checked": 0,
                "final_distinct_keys": len(plan.final_counts),
            }
        )
        report = AuditReport(ok=not errors, errors=errors, checks=checks)
        return report

    for step in plan.steps:
        if step.output_id in seen_outputs:
            errors.append(f"step {step.seq}: duplicate output id {step.output_id}")
        seen_outputs.add(step.output_id)

        if step.fan_in_used > fi:
            errors.append(
                f"step {step.seq}: fan-in {step.fan_in_used} > limit {fi}"
            )
        if not (2 <= step.fan_in_used <= fi):
            errors.append(
                f"step {step.seq}: illegal arity {step.fan_in_used}"
            )

        # Inputs must be live segments.
        for sid in step.input_ids:
            if sid not in live:
                errors.append(
                    f"step {step.seq}: input segment {sid!r} is not live at this point"
                )
            elif sid not in size_by_sid:
                errors.append(f"step {step.seq}: unknown input {sid!r}")

        live_before = sum(live.values())
        if live_before != step.live_before_bytes:
            errors.append(
                f"step {step.seq}: live_before_bytes plan={step.live_before_bytes} "
                f"recomputed={live_before}"
            )

        # Recompute merged counts and encoded size.
        merged: dict[Any, int] = {}
        read_bytes = 0
        for sid in step.input_ids:
            if sid in counts_by_sid:
                for k, v in counts_by_sid[sid].items():
                    merged[k] = merged.get(k, 0) + v
            if sid in size_by_sid:
                read_bytes += size_by_sid[sid]

        if read_bytes != step.read_bytes:
            errors.append(
                f"step {step.seq}: read_bytes plan={step.read_bytes} "
                f"recomputed={read_bytes}"
            )

        write_bytes = codec.encoded_size(merged)
        if write_bytes != step.write_bytes:
            errors.append(
                f"step {step.seq}: write_bytes plan={step.write_bytes} "
                f"codec recompute={write_bytes}"
            )

        if step.kind == "final":
            expected_peak = live_before
            if len(plan.steps) != step.seq:
                errors.append(
                    f"step {step.seq}: kind 'final' must be the last step"
                )
            if step.output_mask != (1 << len(src_runs)) - 1:
                errors.append(f"step {step.seq}: final output mask is not full")
        elif step.kind == "intermediate":
            expected_peak = live_before + write_bytes
        else:
            errors.append(f"step {step.seq}: unknown kind {step.kind!r}")
            expected_peak = step.temp_peak_bytes

        if expected_peak != step.temp_peak_bytes:
            errors.append(
                f"step {step.seq}: temp_peak_bytes plan={step.temp_peak_bytes} "
                f"recomputed={expected_peak}"
            )
        if step.temp_peak_bytes > peak_limit:
            errors.append(
                f"step {step.seq}: peak {step.temp_peak_bytes} exceeds "
                f"limit {temp_peak_bytes}"
            )
        max_peak = max(max_peak, step.temp_peak_bytes)

        expected_after = live_before - read_bytes + write_bytes
        if expected_after != step.space_after_bytes:
            errors.append(
                f"step {step.seq}: space_after_bytes plan={step.space_after_bytes} "
                f"recomputed={expected_after}"
            )

        # Commit the merge: delete inputs, publish output.
        for sid in step.input_ids:
            live.pop(sid, None)
        live[step.output_id] = write_bytes
        size_by_sid[step.output_id] = write_bytes
        counts_by_sid[step.output_id] = merged
        total_read += read_bytes
        total_write += write_bytes

    if total_read != plan.total_read_bytes:
        errors.append(
            f"total_read_bytes plan={plan.total_read_bytes} recomputed={total_read}"
        )
    if total_write != plan.total_write_bytes:
        errors.append(
            f"total_write_bytes plan={plan.total_write_bytes} "
            f"recomputed={total_write}"
        )
    if total_read + total_write != plan.total_bytes:
        errors.append("total_bytes is not read+write")
    if max_peak != plan.peak_temp_bytes:
        errors.append(
            f"peak_temp_bytes plan={plan.peak_temp_bytes} recomputed={max_peak}"
        )
    if plan.peak_temp_bytes > peak_limit:
        errors.append("plan peak exceeds configured limit")

    # At the end exactly one segment remains (unless the trivial n=1 plan).
    if plan.trivial_single_run:
        if len(src_runs) != 1 or plan.steps:
            errors.append("trivial_single_run flag inconsistent with runs/steps")
    elif len(live) != 1:
        errors.append(f"after replay {len(live)} segments remain: {sorted(live)}")
    else:
        only_sid = next(iter(live))
        if only_sid != plan.tree.node_id and not plan.tree.is_leaf:
            # Root node id is merge:<last seq>; output id of last step matches.
            last = plan.steps[-1] if plan.steps else None
            if last is None or only_sid != last.output_id:
                errors.append(f"final live segment {only_sid!r} is not the plan root")

    checks.update(
        {
            "total_read_bytes": total_read,
            "total_write_bytes": total_write,
            "total_bytes": total_read + total_write,
            "peak_temp_bytes": max_peak,
            "steps_checked": len(plan.steps),
            "final_distinct_keys": len(plan.final_counts),
        }
    )
    return AuditReport(ok=not errors, errors=errors, checks=checks)


def audit_step_values(step: MergeStep) -> dict[str, int]:
    """Small helper exposing the arithmetic identity for a single step."""
    return {
        "io_bytes": step.io_bytes,
        "peak_plus_output": step.live_before_bytes
        + (0 if step.kind == "final" else step.write_bytes),
        "after": step.live_before_bytes
        - step.read_bytes
        + step.write_bytes,
    }
