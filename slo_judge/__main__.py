"""Command-line entry point: ``python -m slo_judge --input report.json``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from .pipeline import solve_dict
from .errors import SLOJudgeError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m slo_judge",
        description="Compute sampling-aware SLO quantile bucket bounds.",
    )
    parser.add_argument(
        "--input",
        "-i",
        type=str,
        help="Path to a JSON problem file.  Use '-' to read JSON from stdin.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run the built-in synthetic interleaving scenario and print JSON.",
    )
    return parser


def _demo_payload() -> dict[str, Any]:
    # Same compact scenario used by tests/examples.  See tests for details.
    return {
        "bucket_count": 8,
        "quantile": 0.75,
        "max_allowed_bucket": 4,
        "windows": [
            {
                "period": "2026-12-08T00:00Z",
                "total_requests": 7,
                "sampled": [
                    {"request_id": "req-r1", "bucket": 2},
                    {"request_id": "req-r2", "bucket": 3},
                    {"request_id": "req-r3", "bucket": 5},
                ],
                "omitted": [
                    {"bucket_range": [0, 1]},
                    {"bucket_range": [2, 2]},
                    {"bucket_range": [6, 7]},
                    {"request_id": "req-r7", "bucket_range": [3, 4]},
                ],
            },
            {
                "period": "2026-12-08T01:00Z",
                "total_requests": 6,
                "sampled": [
                    {"request_id": "req-r4", "bucket": 1},
                    {"request_id": "req-r5", "bucket": 4},
                    {"request_id": "req-r6", "bucket": 6},
                ],
                "omitted": [
                    {"request_id": "req-r1", "bucket_range": [1, 3]},
                    {"bucket_range": [0, 0]},
                    {"bucket_range": [3, 5]},
                ],
            },
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.demo:
        payload = _demo_payload()
    elif args.input:
        try:
            if args.input == "-":
                payload = json.load(sys.stdin)
            else:
                with open(args.input, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: cannot read input: {exc}", file=sys.stderr)
            return 2
    else:
        parser.print_help(sys.stderr)
        return 2

    try:
        assessment = solve_dict(payload)
    except (SLOJudgeError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    json.dump(assessment.to_dict(), sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
