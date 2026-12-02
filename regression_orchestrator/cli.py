"""Command-line entry point: ``python -m regression_orchestrator payload.json``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .model import OrchestratorError
from .planner import plan_regression


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m regression_orchestrator",
        description="Plan the fastest stateful offline regression order.",
    )
    parser.add_argument("payload", type=Path, help="Path to a synthetic workbench JSON file")
    parser.add_argument("--full", action="store_true", help="Print the complete evidence report")
    parser.add_argument(
        "--horizon",
        type=int,
        default=None,
        help="Optional maximum cumulative integer duration",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with args.payload.open("r", encoding="utf-8") as handle:
            payload: dict[str, Any] = json.load(handle)
        plan = plan_regression(payload, time_horizon=args.horizon)
    except (OSError, json.JSONDecodeError, OrchestratorError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.full:
        print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=False))
        return 0

    print(f"feasible: {plan['feasible']}")
    print(f"optimal total duration: {plan['total_duration']} integer time units")
    print(f"control points: {', '.join(plan['control_points'])}")
    print("sequence:")
    for step in plan["sequence"]:
        state = step["state_after"]
        print(
            f"  {step['index']:02d}. [{step['kind']:<11}] {step['id']:<28} "
            f"+{step['duration']:<2} t={step['time_end']:<3} "
            f"policy={state.get('policy_id')} stage={state.get('stage')} "
            f"active={state.get('active_session_id')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
