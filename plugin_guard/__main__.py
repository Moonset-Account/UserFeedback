"""Command-line interface: ``python3 -m plugin_guard <program.json>``.

Exit status: 0 accepted, 1 rejected, 2 malformed input or analysis limit.
The verdict (and shortest failing path, if any) is printed to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys

from .analysis import AnalysisLimitError, Rejection, analyze, format_verdict
from .model import ProgramFormatError, load_program, parse_program


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plugin_guard",
        description="Statically verify ownership/borrow discipline of a "
        "restricted-plugin instruction map before loading it.",
    )
    parser.add_argument(
        "program",
        help="path to the JSON instruction map ('-' reads stdin)",
    )
    parser.add_argument(
        "--max-states",
        type=int,
        default=None,
        help="fail closed if exploration exceeds this many (instruction, state) "
        "pairs",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        if args.program == "-":
            document = json.load(sys.stdin)
            program = parse_program(document)
        else:
            program = load_program(args.program)
    except (ProgramFormatError, json.JSONDecodeError, OSError) as exc:
        print(f"malformed program: {exc}", file=sys.stderr)
        return 2

    kwargs = {}
    if args.max_states is not None:
        kwargs["max_states"] = args.max_states
    try:
        verdict = analyze(program, **kwargs)
    except AnalysisLimitError as exc:
        print(f"analysis aborted (refusing to accept): {exc}", file=sys.stderr)
        return 2

    print(format_verdict(verdict))
    return 0 if not isinstance(verdict, Rejection) else 1


if __name__ == "__main__":
    raise SystemExit(main())
