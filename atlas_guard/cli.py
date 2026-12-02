"""Command line entry point: ``python -m atlas_guard scenario.json``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .model import load_layout
from .repair import solve_repair
from .verify import verify_layout


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas_guard",
        description="Atlas layout verification and minimum-rewrite repair planner.",
    )
    parser.add_argument("scenario", type=Path,
                        help="path to the scenario JSON file")
    parser.add_argument("--json-out", type=Path, default=None,
                        help="write full machine-readable report+plan JSON here")
    parser.add_argument("--verify-only", action="store_true",
                        help="only verify; do not run the repair planner")
    parser.add_argument("--gate", action="store_true",
                        help="exit with code 1 when findings exist or no plan is feasible")
    parser.add_argument("--no-text", action="store_true",
                        help="suppress the human-readable report on stdout")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    layout = load_layout(args.scenario)
    report = verify_layout(layout)

    plan = None
    if not args.verify_only:
        plan = solve_repair(layout, report)

    if not args.no_text:
        print(report.render_text())
        if plan is not None:
            print()
            print(plan.render_text())

    if args.json_out is not None:
        payload = {
            "scenario": str(args.scenario),
            "report": report.to_dict(),
            "plan": plan.to_dict() if plan is not None else None,
        }
        args.json_out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if not args.no_text:
            print(f"\n机器可读结果已写入: {args.json_out}")

    if args.gate:
        if report.findings and (plan is None or not plan.feasible):
            return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
