"""Command line entry point.

    python3 -m mountscope scenario.json
    python3 -m mountscope --before old.json --after new.json

Reads UTF-8 JSON from files or ``-`` for standard input and prints a JSON
report.  No other filesystem access is performed (no includes, no plugins).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .analysis import DEFAULT_MODES, analyse
from .changes import compare_scenarios
from .loader import scenario_from_json


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mountscope",
        description="Inspect the effective object and writable range of "
        "virtual positions under ordered mount rules.",
    )
    parser.add_argument("scenario", nargs="?", help="scenario JSON, or - for stdin")
    parser.add_argument("--before", help="earlier scenario JSON for a change report")
    parser.add_argument("--after", help="later scenario JSON for a change report")
    parser.add_argument(
        "--modes",
        default=",".join(DEFAULT_MODES),
        help="comma-separated write modes to decide (default: auto,create,overwrite)",
    )
    parser.add_argument("--indent", type=int, default=2)
    args = parser.parse_args(argv)

    modes = tuple(mode.strip() for mode in args.modes.split(",") if mode.strip())

    try:
        if args.before or args.after:
            if not (args.before and args.after):
                parser.error("--before and --after must be given together")
            before = scenario_from_json(_read(args.before))
            after = scenario_from_json(_read(args.after))
            report = compare_scenarios(before, after, modes=modes)
            payload = report.to_dict()
            payload["summary"] = {
                "changed_paths": list(report.changed_paths()),
                "alias_changes": len(report.alias_changes),
            }
        else:
            if not args.scenario:
                parser.error("give a scenario file (or -), or --before/--after")
            scenario = scenario_from_json(_read(args.scenario))
            payload = analyse(scenario, modes=modes).to_dict()
    except OSError as exc:
        print(f"mountscope: cannot read input: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:  # InputError is a ValueError
        print(f"mountscope: invalid scenario: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(payload, indent=args.indent, sort_keys=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
