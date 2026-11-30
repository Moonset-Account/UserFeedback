"""Command-line replay of a scenario document.

Usage::

    python3 -m labelreplay examples/swap_scenario.json
    python3 -m labelreplay scenario.json --strict

Prints a compact JSON report.  Exit status is 0 on success, 2 on a structural
error, and 3 when ``--strict`` finds an unauthorized downgrade.
"""

from __future__ import annotations

import argparse
import json
import sys

from .engine import UnauthorizedDowngradeError, replay
from .errors import ReplayError
from .scenario import load_scenario


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="labelreplay", description=__doc__)
    parser.add_argument("scenario", help="path to a scenario JSON document")
    parser.add_argument("--strict", action="store_true",
                        help="fail on unauthorized downgrades")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent (default 2)")
    args = parser.parse_args(argv)

    try:
        with open(args.scenario, encoding="utf-8") as fh:
            doc = json.load(fh)
    except OSError as exc:
        print(f"error: cannot read {args.scenario}: {exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"error: {args.scenario} is not valid JSON: {exc}", file=sys.stderr)
        return 2

    try:
        space, layout, commits, auths = load_scenario(doc)
        result = replay(layout, space, commits, auths, strict=args.strict)
    except UnauthorizedDowngradeError as exc:
        print(f"strict violation: {exc}", file=sys.stderr)
        return 3
    except ReplayError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    json.dump(result.as_dict(), sys.stdout, indent=args.indent, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
