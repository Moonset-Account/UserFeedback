"""Command-line entry point: ``python -m bootstrap_verifier verify TASK.json``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .api import verify_bootstrap
from .errors import BootstrapVerifierError
from .loader import load_task
from .engine import VerifyOptions


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bootstrap_verifier",
        description="Verify finite table-driven bootstrap seed convergence and public output equality.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify = subparsers.add_parser("verify", help="verify a JSON task file")
    verify.add_argument("task", type=Path, help="path to the JSON task specification")
    verify.add_argument("--output", "-o", type=Path, default=None, help="write JSON report here")
    verify.add_argument(
        "--strict-roundwise",
        action="store_true",
        help="fail if synchronized public trajectories ever differ, even if they reconverge",
    )
    verify.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        help="optional transition safety limit (cycle detection normally derives a bound)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        task = load_task(args.task)
        options = VerifyOptions(
            max_rounds=args.max_rounds if args.max_rounds is not None else task.options.max_rounds,
            strict_roundwise=task.options.strict_roundwise or bool(args.strict_roundwise),
        )
        report = verify_bootstrap(
            task.seeds,
            task.graph,
            task.policy,
            options,
            task_id=task.task_id,
        )
    except BootstrapVerifierError as exc:
        print(f"bootstrap-verifier: error: {exc}", file=sys.stderr)
        return 2

    json_report = report.to_json()
    if args.output is not None:
        args.output.write_text(json_report + "\n", encoding="utf-8")
        print(
            f"verdict={report.verdict} passed={report.passed} "
            f"report={args.output}"
        )
    else:
        print(json_report)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
