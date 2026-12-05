"""Command-line entry point: ``python3 -m privacy_verify.cli spec.json [--json]``.

The CLI is a thin wrapper over :func:`privacy_verify.analyze`; it reads a
JSON problem specification and prints either a human-readable report or the
JSON-serializable report dictionary.  A contradictory specification is a
successful analysis (exit code 0) with ``status == "contradictory"``; malformed
specifications produce a stderr message and exit code 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .analysis import analyze, format_human_report
from .model import SpecError, load_problem


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m privacy_verify.cli",
        description="Privacy verification for bounded integer biometric bin templates.",
    )
    parser.add_argument("spec", help="Path to a JSON problem specification.")
    parser.add_argument(
        "--json", action="store_true", help="Print the full report as JSON instead of text."
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        problem = load_problem(Path(args.spec))
        report = analyze(problem)
    except (SpecError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        print(f"privacy_verify: error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(format_human_report(report))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
