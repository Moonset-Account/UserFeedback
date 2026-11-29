"""Command line entry point: ``python -m throttle_compliance``.

Reads a JSON document ``{"config": {...}, "events": [...]}`` from a file (or
stdin with ``-``) and prints the compliance report as JSON.  Exit status is 0
when the run is compliant, 1 when violations were found, and 2 on bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List

from .checker import check_compliance
from .report import report_to_json
from .stream import config_from_dict, events_from_records


def _load(path: str) -> Dict[str, Any]:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="throttle_compliance",
        description="Offline confirmation-pacing compliance checker.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        help="JSON stream file, or '-' for stdin (default)",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit compact JSON instead of pretty-printed output",
    )
    return parser


def run(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        document = _load(args.input)
    except (OSError, ValueError) as exc:
        print(f"error: cannot read input: {exc}", file=sys.stderr)
        return 2
    if not isinstance(document, dict) or "events" not in document:
        print("error: input must be an object with an 'events' list", file=sys.stderr)
        return 2
    try:
        config = config_from_dict(document.get("config") or {})
        events = events_from_records(document["events"])
        report = check_compliance(events, config)
    except (TypeError, ValueError) as exc:
        print(f"error: invalid stream: {exc}", file=sys.stderr)
        return 2
    indent = None if args.compact else 2
    print(report_to_json(report, indent=indent))
    return 0 if report.is_compliant else 1


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
