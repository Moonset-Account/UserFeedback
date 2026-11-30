"""Read a JSON review request and print the pair verdicts as JSON."""

from __future__ import annotations

import argparse
import json
import sys

from .loading import puzzle_from_dict
from .model import ExposureModelError
from .solver import TooManyAssignments, analyze


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m exposure_judge",
        description=(
            "Decide, for each pending pixel pair on a sealed negative, whether "
            "the two 12-bit originals must be equal, must differ, or both "
            "remain possible under every calibration-consistent parameter "
            "assignment."
        ),
    )
    parser.add_argument(
        "input",
        help="path to a JSON review request, or '-' to read standard input",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="-",
        help="path for the JSON report, or '-' for standard output",
    )
    parser.add_argument(
        "--compact", action="store_true", help="emit single-line JSON"
    )
    parser.add_argument(
        "--verdicts-only",
        action="store_true",
        help=(
            "omit witnesses and the retained assignment list; keep the verdict "
            "per pair and the assignment count"
        ),
    )
    parser.add_argument(
        "--max-assignments",
        type=int,
        default=None,
        help="cap on the number of enumerated parameter assignments",
    )
    return parser


def _load(path: str):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        data = _load(args.input)
    except OSError as exc:
        print(f"error: cannot read {args.input}: {exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"error: invalid JSON in {args.input}: {exc}", file=sys.stderr)
        return 2

    try:
        puzzle = puzzle_from_dict(data)
        if args.max_assignments is None:
            report = analyze(puzzle)
        else:
            report = analyze(puzzle, max_assignments=args.max_assignments)
    except TooManyAssignments as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ExposureModelError as exc:
        print(f"error: invalid request: {exc}", file=sys.stderr)
        return 2

    payload = report.summary(
        include_witnesses=not args.verdicts_only,
        include_assignments=not args.verdicts_only,
    )
    text = json.dumps(
        payload, indent=None if args.compact else 2, ensure_ascii=False
    )
    if args.output == "-":
        print(text)
    else:
        try:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except OSError as exc:
            print(f"error: cannot write {args.output}: {exc}", file=sys.stderr)
            return 2

    # Exit code 0: at least one explanation; 1: no explanation at all.
    return 0 if report.satisfiable else 1
