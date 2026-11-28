"""Command-line front end for :mod:`stackplan`.

Usage::

    python3 -m stackplan --program program.json --trace trace.txt [--budget N]
                        [--json]

The program file is JSON::

    {
      "max_depth": 8,
      "callback_scope": "exclusive",
      "calls": {
        "main":     {"kind": "normal", "frame_size": 2000},
        "work":     {"kind": "normal", "frame_size": 1900},
        "dispatch": {"kind": "callback", "frame_size": 300,
                     "branches": ["fast", "slow"]},
        "spin":     {"kind": "tail", "frame_size": 700}
      }
    }

The trace file holds one event per line (or ``;``-separated commands), using
the syntax documented in :mod:`stackplan.events`.

Exit codes: ``0`` analysis completed, ``1`` the trace was rejected (malformed
or illegal event), ``2`` bad usage or unreadable input.  ``--budget`` adds a
non-zero exit (``3``) when the reported peak exceeds the budget.
"""

from __future__ import annotations

import argparse
import json
import sys

from .analyzer import analyze
from .description import CallSpec, Description
from .errors import StackPlanError

EXIT_OK = 0
EXIT_REJECTED = 1
EXIT_USAGE = 2
EXIT_OVER_BUDGET = 3


def load_program(path: str) -> Description:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("program JSON must be an object")

    raw_calls = data.get("calls")
    if not isinstance(raw_calls, dict) or not raw_calls:
        raise ValueError("program JSON needs a non-empty 'calls' object")

    specs = {}
    for name, entry in raw_calls.items():
        if not isinstance(entry, dict):
            raise ValueError(f"call {name!r} must be an object")
        kind = entry.get("kind")
        frame_size = entry.get("frame_size")
        branches = tuple(entry.get("branches", ()))
        specs[name] = CallSpec(name, kind, frame_size, branches)

    return Description(
        specs,
        max_depth=data.get("max_depth", 8),
        callback_scope=data.get("callback_scope", "exclusive"),
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="stackplan", description="Stack reservation analyzer"
    )
    parser.add_argument("--program", required=True, help="JSON call description")
    parser.add_argument("--trace", required=True, help="trace file ('-' for stdin)")
    parser.add_argument("--budget", type=int, default=None,
                        help="flag the first event exceeding this many bytes")
    parser.add_argument("--json", action="store_true", help="emit JSON not text")
    args = parser.parse_args(argv)

    if args.budget is not None and args.budget < 0:
        print("stackplan: --budget must be >= 0", file=sys.stderr)
        return EXIT_USAGE

    try:
        program = load_program(args.program)
    except (OSError, ValueError) as error:
        print(f"stackplan: cannot load program: {error}", file=sys.stderr)
        return EXIT_USAGE

    try:
        if args.trace == "-":
            trace_text = sys.stdin.read()
        else:
            with open(args.trace, "r", encoding="utf-8") as handle:
                trace_text = handle.read()
    except OSError as error:
        print(f"stackplan: cannot read trace: {error}", file=sys.stderr)
        return EXIT_USAGE

    try:
        analysis = analyze(program, trace_text)
    except StackPlanError as error:
        print(f"stackplan: trace rejected: {error}", file=sys.stderr)
        return EXIT_REJECTED

    if args.json:
        payload = analysis.to_dict()
        if args.budget is not None:
            excess = analysis.first_excess(args.budget)
            payload["budget"] = args.budget
            payload["first_excess"] = (
                None
                if excess is None
                else {
                    "seq": excess.seq,
                    "event": excess.event.describe(),
                    "total": excess.total,
                }
            )
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(analysis.report())
        if args.budget is not None:
            excess = analysis.first_excess(args.budget)
            if excess is None:
                print(f"budget {args.budget}B: fits (peak {analysis.peak_bytes}B)")
            else:
                print(
                    f"budget {args.budget}B: first excess at event #{excess.seq} "
                    f"({excess.event.describe()}) with {excess.total}B"
                )

    if analysis.violations:
        return EXIT_REJECTED
    if args.budget is not None and analysis.first_excess(args.budget) is not None:
        return EXIT_OVER_BUDGET
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
