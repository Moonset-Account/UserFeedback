"""Command-line interface for grid_privacy.

Usage::

    python3 -m grid_privacy solve --input case.json [--output result.json]
    cat case.json | python3 -m grid_privacy solve

The input/output JSON schemas are documented in README.md. The process exits
with status 0 when the solver ran to completion (including an
``"status": "infeasible"`` answer); malformed input or an active-cell limit
violation exits with status 1 and a message on stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .core import GridPrivacyError, load_payload, solve_dict


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grid_privacy",
        description="Find the minimum-level-drop ancestor mapping that satisfies "
        "per-trip distance errors and the distinct-participant threshold.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    solve = sub.add_parser("solve", help="solve one JSON case")
    solve.add_argument(
        "-i", "--input",
        help="path to the input JSON file (default: read stdin)",
    )
    solve.add_argument(
        "-o", "--output",
        help="path for the result JSON (default: stdout)",
    )
    solve.add_argument(
        "--indent", type=int, default=2, help="JSON indentation (default: 2)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.input:
            payload = load_payload(args.input)
        else:
            payload = json.load(sys.stdin)
        result = solve_dict(payload)
        text = json.dumps(result, ensure_ascii=False, indent=args.indent) + "\n"
        if args.output:
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(text)
        else:
            sys.stdout.write(text)
    except GridPrivacyError as exc:
        print(f"grid_privacy: error: {exc}", file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError) as exc:
        print(f"grid_privacy: cannot read input: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
