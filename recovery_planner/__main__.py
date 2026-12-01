"""Command-line entry point: ``python -m recovery_planner [spec.json]``.

Reads a JSON spec (see README.md and examples/sample_spec.json), prints the
plan result as JSON to stdout. Exit status is 0 when both targets are
recoverable, 2 when the request is valid but recovery is impossible, and 1
for input/usage errors.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .model import PlanningInputError
from .spec_io import plan_recovery_dict


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m recovery_planner",
        description="Plan rounds of chunk reads to recover two XOR targets.",
    )
    parser.add_argument(
        "spec_path",
        nargs="?",
        help="path to a JSON spec file; omit to read the spec from stdin",
    )
    parser.add_argument("--indent", type=int, default=2, help="JSON indent (default 2)")
    args = parser.parse_args(argv)

    try:
        if args.spec_path:
            spec = json.loads(Path(args.spec_path).read_text(encoding="utf-8"))
        else:
            spec = json.load(sys.stdin)
        result = plan_recovery_dict(spec)
    except (PlanningInputError, json.JSONDecodeError, OSError) as exc:
        print(f"recovery_planner: error: {exc}", file=sys.stderr)
        return 1

    json.dump(result, sys.stdout, ensure_ascii=False, indent=args.indent)
    sys.stdout.write("\n")
    return 0 if result["recoverable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
