"""Minimal runnable demo: print the optimum for the hand-computed short trace.

Run from the repository root:

    python3 demo_hand_trace.py
"""

from __future__ import annotations

from sampling import solve

from tests.test_hand_trace import build_trace


def main() -> None:
    schedule, mappings, targets, samples = build_trace()
    result = solve(
        schedule,
        mappings,
        targets,
        samples,
        slots_per_core=2,
        reprogram_budget=None,
        max_slot_log2=12,
    )
    result.assert_full_coverage()

    print("epochs:")
    for epoch in result.epochs:
        print(
            f"  e{epoch.index} t=[{epoch.start},{epoch.end}) "
            f"tid={epoch.tid} core={epoch.core} "
            f"switch_in={epoch.context_switch_in}"
        )

    print("\nper-core layouts (base, size, kind):")
    for plan in result.core_plans:
        print(f"  core {plan.core}:")
        for i, layout in enumerate(plan.layouts):
            desc = ", ".join(
                f"(0x{s.base:x},0x{s.size:x},{s.kind})" for s in sorted(
                    layout, key=lambda x: (x.base, x.size, x.kind)
                )
            ) or "(empty)"
            print(f"    epoch {i}: {desc}")
        print(
            f"    initial_writes={plan.initial_writes} "
            f"reprograms={plan.reprograms} "
            f"interrupts={plan.interrupt_count} "
            f"irrelevant={plan.irrelevant_interrupt_count}"
        )

    print("\nsample attribution:")
    for a in result.attributions:
        kind = a.sample.kind
        slots = ",".join(
            f"0x{s.base:x}/0x{s.size:x}" for s in a.matched_slots
        ) or "-"
        print(
            f"  t={a.sample.time:>2} VA=0x{a.sample.vaddr:x} {kind} "
            f"PA=0x{a.paddr:x} core={a.core} target={a.is_target} "
            f"interrupt={a.interrupt} slots=[{slots}]"
        )

    print(
        "\noptimum: "
        f"irrelevant={result.irrelevant_interrupt_count} "
        f"reprograms={result.reprograms} "
        f"initial_writes={result.initial_writes} "
        f"total_slot_writes={result.total_slot_writes} "
        f"interrupts={result.interrupt_count} "
        f"context_switches={result.context_switches} "
        f"coverage={result.covered_target_sample_count}/"
        f"{result.target_sample_count}"
    )


if __name__ == "__main__":
    main()
