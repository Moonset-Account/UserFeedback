#!/usr/bin/env python3
"""Local synthetic end-to-end demonstration of atlas_guard.

Run from anywhere:

    python3 /path/to/workspace/demo.py

It builds the canonical acceptance layout and the focused edge/interleaving
fixtures, verifies them, solves the minimum-cost repair, and prints the
recomputable traces.  This script is also the manual evidence for the README's
"validation scope" section; the authoritative checks are tests/.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from atlas_guard.fixtures import (  # noqa: E402
    canonical_acceptance_layout,
    clean_layout,
    cross_tenant_unrepairable_layout,
    edge_rule_layout,
    mip_interpolation_layout,
    move_block_layout,
)
from atlas_guard.repair import solve_repair  # noqa: E402
from atlas_guard.verify import evaluate_mip_pair, verify_layout  # noqa: E402
from fractions import Fraction  # noqa: E402


def show(title: str, layout) -> None:
    print("\n" + "#" * 78)
    print(f"# {title}")
    print("#" * 78)
    report = verify_layout(layout)
    print(report.render_text())
    plan = solve_repair(layout, report)
    print()
    print(plan.render_text())
    if plan.feasible and plan.report_after is not None:
        assert not plan.report_after.findings, "repaired layout still has findings"


def main() -> int:
    show("Canonical acceptance: L0 clean, L1 overflow into free gap",
         canonical_acceptance_layout())
    show("Clean normal layout", clean_layout())
    show("Cross-tenant collision without free slots (infeasible repair)",
         cross_tenant_unrepairable_layout())
    show("Move-block misplacement fixture", move_block_layout())
    show("Clamp-to-edge rule suppresses raw neighbor leak",
         edge_rule_layout("clamp_to_edge"))

    print("\n" + "#" * 78)
    print("# Mip interpolation: both nonzero layers are evaluated")
    print("#" * 78)
    layout = mip_interpolation_layout()
    sample = layout.samples[0]
    for mip in (Fraction(0), Fraction(1, 2), Fraction(1)):
        pairs = evaluate_mip_pair(layout, sample, mip)
        desc = ", ".join(
            f"L{ev.level}(w={w}, findings={len(ev.findings_hits)})"
            for ev, w in pairs
        )
        print(f"mip={mip}: evaluated -> {desc}")
    report = verify_layout(layout)
    print("range-based verification findings:", len(report.findings),
          "levels:", sorted({f.level for f in report.findings}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
