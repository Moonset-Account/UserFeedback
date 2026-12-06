"""Command-line entry point.

Usage:
    python -m planner.cli request.json [output.json]

With no file argument (or ``-``) the request is read from standard input.
Only the Python standard library is used.
"""

from __future__ import annotations

import json
import sys
from typing import Sequence

from .common import PlannerError
from .planner import plan


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] not in ("-",):
        with open(args[0], "r", encoding="utf-8") as handle:
            request = json.load(handle)
        out_path = args[1] if len(args) > 1 else None
    else:
        request = json.load(sys.stdin)
        out_path = args[1] if len(args) > 1 else None

    result = plan(request)
    payload = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)

    if out_path:
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PlannerError as exc:  # pragma: no cover - CLI error path
        print(f"planner error: {exc}", file=sys.stderr)
        raise SystemExit(2)
