"""Command line interface: ``python -m privacy_precheck.cli request.json``.

The request file uses the JSON schema documented in README.md.  The full
:class:`~privacy_precheck.PrecheckResult` is written as JSON with ``-o``;
otherwise a human-readable summary is printed.  Exit codes:

* 0 - analysis completed (use ``--fail-on-infeasible`` to exit 1 when the
  request is infeasible);
* 2 - could not read/parse the request file.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .planner import precheck


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m privacy_precheck.cli",
        description="Precheck whether an arithmetic graph can reach its published precision.",
    )
    p.add_argument("request", type=Path, help="path to the request JSON file")
    p.add_argument("-o", "--output", type=Path, default=None,
                   help="write the full JSON result to this file")
    p.add_argument("--fail-on-infeasible", action="store_true",
                   help="exit with code 1 when the precheck is infeasible")
    p.add_argument("--compact", action="store_true",
                   help="use compact JSON for --output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        raw = args.request.read_text(encoding="utf-8")
        data: dict[str, Any] = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read request {args.request}: {exc}", file=sys.stderr)
        return 2

    result = precheck(data)

    if args.output is not None:
        payload = json.dumps(
            result.to_dict(),
            indent=None if args.compact else 2,
            ensure_ascii=False,
            allow_nan=False,
        )
        try:
            args.output.write_text(payload + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write result {args.output}: {exc}", file=sys.stderr)
            return 2
        print(f"wrote full result to {args.output}")

    print(result.summary())
    if result.feasible and result.plan is not None:
        print(f"validation: {'PASS' if result.plan.valid else 'FAIL'} "
              f"({len(result.plan.validation_errors)} errors)")
    if args.fail_on_infeasible and not result.feasible:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
