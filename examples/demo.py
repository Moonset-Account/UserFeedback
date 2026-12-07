#!/usr/bin/env python3
"""Offline end-to-end demo for the heap relocation planner.

Runs every built-in synthetic scenario through the exact optimizer, rebuilds
the relocated heap image, walks all narrow references from the rebuilt bytes
and prints the resulting layout.  No network, no third-party dependencies.

Run from the repository root:

    python3 examples/demo.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import SCENARIO_NAMES, scenario  # noqa: E402
from heap_planner.verify import relocate_and_verify  # noqa: E402


def main() -> int:
    for name in SCENARIO_NAMES:
        spec = scenario(name)
        result = relocate_and_verify(spec)
        plan = result.plan

        print(f"\n=== {name} ===")
        print(
            f"heap=[0x{spec.heap_start:x},0x{spec.heap_end:x}) "
            f"optimal={plan.optimal} trampoline_bytes={plan.trampoline_bytes} "
            f"trampolines={plan.trampoline_count} nodes={plan.nodes_explored}"
        )
        print("  objects:")
        for obj in spec.objects:
            addr = plan.object_addresses[obj.id]
            pinned = "fixed" if obj.fixed_address is not None else "movable"
            print(
                f"    {obj.id:<9s} addr=0x{addr:04x} size={obj.size:3d} "
                f"align={obj.alignment:<3d} {pinned:<7s} base={plan.base_choices[obj.id]}"
            )
        for tramp in plan.trampolines:
            print(
                f"  trampoline {tramp.id} addr=0x{tramp.address:04x} "
                f"size={tramp.size} -> target={tramp.target} "
                f"serves={','.join(tramp.served_refs)}"
            )
        for route in plan.routes:
            extra = (
                f" tramp={route.trampoline_id}" if route.mode == "trampoline" else ""
            )
            print(
                f"  ref {route.ref_id:<4s} {route.source}->{route.target} "
                f"mode={route.mode:<10s} base={route.base_id} "
                f"offset={route.encoded_offset:>6d} "
                f"reached=0x{route.reach_address:x}{extra}"
            )
        status = "PASS" if result.report.ok else "FAIL"
        print(f"  byte rebuild + identity verification: {status} "
              f"({len(result.report.references)} references, "
              f"{len(result.report.identity_checks)} identity cookies)")
        if not result.report.ok:
            print(result.report.summary())
            return 1

    print("\nAll demo scenarios planned, rebuilt and identity-verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
