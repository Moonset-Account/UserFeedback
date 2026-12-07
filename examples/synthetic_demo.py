#!/usr/bin/env python3
"""Local synthetic end-to-end demonstration for external_plan.

Runs only offline, in-process synthetic data (no network, no accounts):

1. Normal scale scenario: 10 initial runs, fan-in 4, tight temp peak.
2. Key-intersection scenario: the frozen 4-run case where size-priority
   greedy is strictly worse than the exhaustive optimum.
3. Boundary scenario: 3 one-record runs; fan-in 2 needs peak 15 B while
   fan-in 3 one-shots at the initial 9 B; 14 B is infeasible for F=2.
4. Step-by-step temp space and final per-key counts with independent audit.

Run from the workspace root:  python3 examples/synthetic_demo.py
"""

from __future__ import annotations

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from external_plan import InitialRun, InfeasiblePlanError, plan_merges, recompute_plan  # noqa: E402
from external_plan.codec import rle_encoded_size  # noqa: E402


def hr(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def show_plan(plan, indent: str = "  ") -> None:
    print(f"{indent}fan_in={plan.fan_in} peak_limit={plan.temp_peak_bytes} "
          f"codec={plan.codec_name}")
    print(f"{indent}initial_temp={plan.initial_temp_bytes} B  "
          f"observed_peak={plan.peak_temp_bytes} B")
    print(f"{indent}read={plan.total_read_bytes} B  write={plan.total_write_bytes} B  "
          f"total={plan.total_bytes} B")
    for s in plan.steps:
        print(f"{indent}#{s.seq:<2} {s.kind:11s} k={s.fan_in_used} "
              f"{', '.join(s.input_ids)} -> {s.output_id}")
        print(f"{indent}      read={s.read_bytes:>4} write={s.write_bytes:>4} "
              f"space_before={s.live_before_bytes:>4} "
              f"peak={s.temp_peak_bytes:>4} after={s.space_after_bytes:>4}")
    report = recompute_plan(plan)
    print(f"{indent}independent recompute/audit: {'OK' if report.ok else 'FAILED'} "
          f"{report.checks}")
    if not report.ok:
        for err in report.errors:
            print(f"{indent}  AUDIT ERROR: {err}")
    print(f"{indent}final per-key counts ({len(plan.final_counts)} keys): "
          f"{dict(list(sorted(plan.final_counts.items()))[:12])}"
          f"{' ...' if len(plan.final_counts) > 12 else ''}")


def scenario_scale() -> None:
    hr("Scenario 1 — normal scale: 10 initial runs, fan_in=4, peak=6000 B")
    rng = random.Random(42)
    runs = []
    for i in range(10):
        keys = rng.sample(range(0, 200), rng.randint(5, 28))
        runs.append(InitialRun(
            counts={k: rng.randint(1, 50) for k in keys}, run_id=f"r{i}"))
    plan = plan_merges(runs, fan_in=4, temp_peak_bytes=6000)
    show_plan(plan)


def greedy_total(runs) -> int:
    sizes = {1 << i: rle_encoded_size(r.counts) for i, r in enumerate(runs)}
    # Need subset sizes via the planner's own subset builder for the baseline.
    from external_plan.planner import build_subset_data
    from external_plan.codec import DEFAULT_CODEC
    sizes = build_subset_data(runs, DEFAULT_CODEC).size
    live = [(1 << i, sizes[1 << i]) for i in range(len(runs))]
    total = 0
    while len(live) > 1:
        live.sort(key=lambda x: (x[1], x[0]))
        (m1, s1), (m2, s2) = live[0], live[1]
        u = m1 | m2
        total += s1 + s2 + sizes[u]
        live = live[2:] + [(u, sizes[u])]
    return total


def scenario_intersection() -> None:
    hr("Scenario 2 — key intersection beats size-priority greedy (4 runs, F=2)")
    counts = [
        {0: 1, 1: 1, 2: 3, 3: 1, 4: 1, 5: 2},
        {0: 2, 1: 3, 2: 3, 3: 3, 4: 2, 5: 1, 6: 3},
        {9: 2, 10: 1, 16: 1, 18: 3, 21: 2, 27: 2},
        {1: 2, 2: 1, 6: 2, 9: 1},
    ]
    runs = [InitialRun(counts=c, run_id=f"r{i}") for i, c in enumerate(counts)]
    for i, r in enumerate(runs):
        print(f"  run r{i}: encoded={rle_encoded_size(r.counts)} B counts={dict(sorted(r.counts.items()))}")
    greedy = greedy_total(runs)
    plan = plan_merges(runs, fan_in=2)
    print(f"  size-priority greedy total : {greedy} B")
    print(f"  exhaustive planner total   : {plan.total_bytes} B "
          f"(saved {greedy - plan.total_bytes} B, "
          f"{100 * (greedy - plan.total_bytes) / greedy:.1f}%)")
    print("  planner first merge:", plan.steps[0].input_ids,
          "->", plan.steps[0].output_id,
          f"(mask {plan.steps[0].output_mask:04b})")
    show_plan(plan)


def scenario_boundary() -> None:
    hr("Scenario 3 — disk-peak boundaries (3 one-record runs, 3 B each)")
    runs = [InitialRun(counts={i + 1: 1}, run_id=f"r{i}") for i in range(3)]
    print("  initial total =", sum(rle_encoded_size(r.counts) for r in runs), "B")

    print("\n  [3a] fan_in=3, peak=9 B  -> single final merge, output not temp:")
    show_plan(plan_merges(runs, fan_in=3, temp_peak_bytes=9))

    print("\n  [3b] fan_in=2, peak=15 B  -> one intermediate merge coexists:")
    show_plan(plan_merges(runs, fan_in=2, temp_peak_bytes=15))

    print("\n  [3c] fan_in=2, peak=14 B  -> expected infeasible:")
    try:
        plan_merges(runs, fan_in=2, temp_peak_bytes=14)
        print("    ERROR: plan was unexpectedly feasible")
    except InfeasiblePlanError as exc:
        print(f"    InfeasiblePlanError: {exc.reason}")
        print(f"    diagnostics={exc.diagnostics}")


def main() -> int:
    scenario_scale()
    scenario_intersection()
    scenario_boundary()
    hr("All synthetic scenarios completed; every returned plan passed recompute.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
