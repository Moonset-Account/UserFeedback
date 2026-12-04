#!/usr/bin/env python3
"""Run the library on the bundled synthetic interleaving dataset.

Usage:
    python3 examples/demo.py [--pool roster|all]

No third-party dependencies and no network access are used.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running directly from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recovery_drill import build_drill_request, format_drill_plan, plan_drill  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthetic recovery-drill demo")
    parser.add_argument(
        "--pool",
        choices=("roster", "all"),
        default="roster",
        help="witness candidate pool per outage scenario (default: roster)",
    )
    args = parser.parse_args()

    request = build_drill_request()
    plan = plan_drill(request, pool=args.pool)
    print(format_drill_plan(plan))
    print("场景可行性汇总:")
    for scenario in plan.scenarios:
        print(
            f"  - {scenario.scenario_id:<24} "
            f"max={scenario.max_fillable}/{scenario.total_positions} "
            f"feasible={scenario.feasible}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
