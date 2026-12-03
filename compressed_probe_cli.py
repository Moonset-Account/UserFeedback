"""Command-line entry point: plan compressed probes and optionally run them.

Examples
--------
Plan only (prints the minimum round count, each probe vector, and the decode
rule)::

    python3 -m compressed_probe plan --ncols 14 \\
        --pattern "0,1,2;2,3,4;4,5,6" \\
        --switch "7:0,3" --switch "8:5,12"

Plan, execute against a JSON Jacobian, and print the decoded coordinates::

    python3 compressed_probe_cli.py run --ncols 3 \\
        --jacobian '[[5,0,0],[0,7,0]]'

``--pattern`` is ``;``-separated rows of comma-separated column indices.
``--switch`` is ``ID:col,col``.  In ``run`` mode the bound is derived from the
``--jacobian`` JSON: a ``null`` entry means "outside the caller's bound", any
number (including ``0``) means "may be non-zero here", so the synthetic engine
can be checked end to end.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Dict, List, Optional

import compressed_probe as cp


def _parse_pattern(text: str) -> List[List[int]]:
    rows: List[List[int]] = []
    for row_text in text.split(";"):
        row_text = row_text.strip()
        if not row_text:
            continue
        rows.append([int(part) for part in row_text.split(",") if part.strip()])
    return rows


def _parse_switches(values: Optional[List[str]]) -> Dict[int, List[int]]:
    switches: Dict[int, List[int]] = {}
    for value in values or []:
        sid_text, members_text = value.split(":", 1)
        switches[int(sid_text)] = [
            int(part) for part in members_text.split(",") if part.strip()
        ]
    return switches


def _load_jacobian(text: str):
    data = json.loads(text)
    if not isinstance(data, list):
        raise SystemExit("--jacobian must be a JSON array of rows")
    pattern: List[List[int]] = []
    matrix = {}
    for r, row in enumerate(data):
        if not isinstance(row, list):
            raise SystemExit(f"--jacobian row {r} must be an array")
        pattern.append([])
        for c, value in enumerate(row):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise SystemExit(f"--jacobian[{r}][{c}] must be a number or null")
            pattern[r].append(c)
            matrix[(r, c)] = value
    return tuple(tuple(row) for row in pattern), matrix


def _cmd_plan(args: argparse.Namespace) -> int:
    pattern = _parse_pattern(args.pattern)
    plan = cp.plan_probes(args.ncols, pattern, _parse_switches(args.switch))
    print(cp.render_plan(plan))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    pattern, matrix = _load_jacobian(args.jacobian)
    nrows = len(pattern)

    def derivative(x):
        out = [0.0] * nrows
        for (r, c), v in matrix.items():
            if x[c]:
                out[r] += v
        return out

    plan, report = cp.compress(
        args.ncols, pattern, derivative, _parse_switches(args.switch)
    )
    print(cp.render_plan(plan))
    print()
    for (row, column), value in sorted(report.values.items()):
        print(f"J[{row},{column}] = {value}")
    if report.zeros:
        print("real zeros:", ", ".join(f"(r{r},c{c})" for r, c in report.zeros))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="compressed_probe", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan_parser = sub.add_parser("plan", help="compute the probe plan")
    plan_parser.add_argument("--ncols", type=int, required=True)
    plan_parser.add_argument("--pattern", required=True, help="rows: 'a,b;c,d'")
    plan_parser.add_argument("--switch", action="append", help="ID:col,col")
    plan_parser.set_defaults(func=_cmd_plan)

    run_parser = sub.add_parser("run", help="plan, run on a synthetic engine, decode")
    run_parser.add_argument("--ncols", type=int, required=True)
    run_parser.add_argument("--jacobian", required=True, help="JSON rows, null = zero")
    run_parser.add_argument("--switch", action="append", help="ID:col,col")
    run_parser.set_defaults(func=_cmd_run)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except cp.ProbePlanError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
