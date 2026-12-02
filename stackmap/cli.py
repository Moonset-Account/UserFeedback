"""Command line interface: ``python -m stackmap verify program.json``.

Reads a JSON program spec (see README.md), prints the JSON verification
report to stdout and exits with status 0 when the stack maps are valid,
1 when a conflict was found, 2 for a malformed input / usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .analyzer import verify_dict


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stackmap",
        description="Verify bytecode stack maps (labels, locals, type tree, "
        "exception ranges).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    verify_cmd = sub.add_parser("verify", help="verify a JSON program spec")
    verify_cmd.add_argument("program", type=Path, help="path to a JSON program file")
    verify_cmd.add_argument(
        "--pretty", action="store_true", help="indent the JSON output"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "verify":  # pragma: no cover - argparse required subcommand
        parser.print_help()
        return 2

    try:
        raw = Path(args.program).read_text(encoding="utf-8")
        spec = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        report = {"ok": False, "error": {
            "kind": "input_error", "message": str(exc), "path": []}}
        print(json.dumps(report, indent=2 if args.pretty else None,
                         ensure_ascii=False))
        return 2

    report = verify_dict(spec)
    print(json.dumps(report, indent=2 if args.pretty else None, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
