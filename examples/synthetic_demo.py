#!/usr/bin/env python3
"""End-to-end synthetic demo for pipeorch.

Runs, with fully local made-up data:

1. The maximum-envelope instance (6 configs / 4 conditions / 3 rounds /
   2 slots): solves the minimum-worst-time robust decision tree, renders it,
   and replays every scenario x loss-placement leaf path.
2. The indistinguishability instance (a candidate condition whose only
   matching combination is forbidden): reports the inseparable class and
   shows strict scenario mode is infeasible.
3. A live runtime execution with an injected mid-investigation loss, showing
   the round batches, cold/hot modes, timeline and final diagnosis.

Run from the repository root::

    python3 examples/synthetic_demo.py

No network access and no third-party dependencies are involved.
"""

from __future__ import annotations

import os
import sys

# Allow running directly from a checkout without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeorch import (  # noqa: E402
    replay,
    solve,
)
from pipeorch.runtime import run_synthetic  # noqa: E402
from pipeorch.synthetic import (  # noqa: E402
    demo_instance,
    indistinguishable_instance,
    three_round_instance,
)


def section(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def main() -> int:
    # ------------------------------------------------------------------
    # 1. Main maximum-envelope instance
    # ------------------------------------------------------------------
    section("1. Maximum envelope: 6 configs / 4 conditions / 3 rounds / 2 slots")
    inst = demo_instance()
    print(f"instance: {inst.name}")
    print(f"configs:  {', '.join(c.id + '(' + c.label + ')' for c in inst.configs)}")
    print(f"conditions: {', '.join(c.id + ' [' + c.description + ']' for c in inst.conditions)}")
    print("forbidden:")
    for fb in inst.forbidden:
        print(f"  - {fb.name}: {fb.pattern}  ({fb.reason})")
    print("image start times (cold/hot, seconds):")
    for img, prof in inst.image_times.items():
        print(f"  - {img}: cold={prof.cold:g} hot={prof.hot:g}")

    result = solve(inst)
    print(f"\nSolver: feasible={result.feasible} "
          f"optimal worst-case time={result.optimal_worst_time:g}s "
          f"fully_identifiable={result.fully_identifiable}")
    print(f"search stats: {result.stats.as_dict()}")
    print("\nOptimal decision tree (truncated rendering below; full tree via result.render()):")
    tree_text = result.render()
    print("\n".join(tree_text.splitlines()[:40]))
    print(f"... [{len(tree_text.splitlines())} rendered lines total]")

    report = replay(result)
    print("\nReplay audit:")
    print(report.summary())
    print(f"distinct policy leaf paths (history manifests): {len(report.leaf_paths)}")
    print("First 6 leaf-path manifests:")
    for lp in report.leaf_paths[:6]:
        print(f"  * label={lp['label']:<28} depth={lp['depth']} "
              f"worst_t={lp['worst_trace_time']:g}s loss={lp['with_loss']} "
              f"scenarios={lp['scenarios']}")
        print(f"      path: {lp['path']}")

    # ------------------------------------------------------------------
    # 2. Indistinguishable / forbidden-only condition
    # ------------------------------------------------------------------
    section("2. Indistinguishable conditions (condition observable only via a forbidden combo)")
    inst2 = indistinguishable_instance()
    result2 = solve(inst2)
    print(f"class-mode solve: feasible={result2.feasible} "
          f"worst={result2.optimal_worst_time:g}s "
          f"fully_identifiable={result2.fully_identifiable}")
    print("equivalence classes:")
    for cls in result2.classes:
        print(f"  - {cls.display()}  vector={''.join('1' if b else '0' for b in cls.vector)}")
    print("inseparable groups reported:")
    for group in result2.inseparable_groups:
        print(f"  - {group}")
    print("observability:")
    for obs in result2.observability:
        print(f"  - {obs.condition_id}: matched={obs.matched_config_ids} "
              f"blocked_by_forbidden={obs.blocked_by_forbidden} "
              f"indistinguishable_from={obs.indistinguishable_from}")
    report2 = replay(result2)
    print(report2.summary())

    strict = solve(inst2, identify="scenario")
    print(f"strict scenario-mode solve: feasible={strict.feasible} "
          f"(expected False: normal and f_lto have identical vectors over allowed configs)")

    # ------------------------------------------------------------------
    # 3. Live runtime with a loss interleaved at the last round
    # ------------------------------------------------------------------
    section("3. Live orchestration: three-round instance with a round-3 loss")
    inst3 = three_round_instance()
    result3 = solve(inst3)
    report3 = replay(result3)
    print(report3.summary())
    # Pick a real replayed trace whose single loss happens at round index 2
    # (the third round), so the runtime injection is guaranteed to be reached.
    target = next(
        t for t in report3.traces
        if t.had_loss and t.loss_round == 2 and len(t.rounds) == 3
    )
    print(f"selected replayed trace: scenario={target.scenario_id} "
          f"loss=(round={target.loss_round}, slot={target.loss_slot}) "
          f"replayed_time={target.total_time:g}s label={target.label}")
    record, runner = run_synthetic(
        result3, target.scenario_id, loss=(target.loss_round, target.loss_slot)
    )
    print("ExecutionRecord from the live Orchestrator (SyntheticRunner):")
    for r in record.rounds:
        print(f"  Round {r.round_index + 1} (node round_index={r.round_index}) "
              f"cumulative {r.cumulative_start:g}->{r.cumulative_end:g}s "
              f"round_duration={r.round_duration:g}s")
        for s in r.slots:
            print(f"    slot{s.slot}: {s.config_id} image={s.image} "
                  f"{s.start_mode.upper()} start={s.start_cost:g} "
                  f"duration={s.duration:g} status={s.status.value}")
        print(f"    observation={[e.value if e is not None else '-' for e in r.observation]}")
    print(f"total virtual time={record.total_time:g}s diagnosis={record.diagnosis.display()}")
    print(f"runner calls: {runner.calls}")
    assert record.total_time == target.total_time
    assert record.diagnosis.label_id == target.label
    assert len(runner.losses_injected) == 1

    section("DONE: demo completed; all embedded assertions passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
