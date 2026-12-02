"""Command line interface: restore one variable from a JSON scenario file.

Example::

    python3 -m varrestore tests/fixtures/debug_session.json \\
        --variable x --pc 0x401090 --inline inner@0x401080

Multiple ``--inline`` options build the inline instance path from outermost to
innermost.  Without ``--inline`` the root path ``()`` is used.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .engine import Restorer
from .loader import load_scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m varrestore",
        description="Restore readable bits of a variable from a snapshot scenario JSON.",
    )
    parser.add_argument("scenario", type=Path, help="path to the JSON scenario file")
    parser.add_argument("-n", "--variable", required=False,
                        help="variable name to restore (required unless --list-variables)")
    parser.add_argument("-p", "--pc", required=False,
                        help="paused instruction address (int or 0x.. hex string)")
    parser.add_argument(
        "-i", "--inline", action="append", default=[], metavar="INSTANCE_KEY",
        help="inline call instance key; repeat for nested inline layers "
             "(outermost first)",
    )
    parser.add_argument("--list-variables", action="store_true",
                        help="list variable names in the scenario and exit")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    table, snapshot = load_scenario(args.scenario)
    if args.list_variables:
        for name in table.names():
            print(name)
        return 0

    if not args.variable:
        parser.error("--variable/-n is required unless --list-variables is given")
    if args.pc is None:
        parser.error("--pc/-p is required unless --list-variables is given")

    result = Restorer(table, snapshot).restore(
        args.variable, args.pc, inline_path=args.inline or None
    )
    json.dump(result.to_dict(), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
