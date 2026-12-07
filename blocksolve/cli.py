"""Command line interface for ``blocksolve``.

Examples
--------
Solve an exact block system described by a JSON file::

    python -m blocksolve solve system.json

Plan a finite-slot schedule and print the retain/release trace::

    python -m blocksolve solve system.json --slots 3 --trace

Write the full plan + exact solution to a file::

    python -m blocksolve solve system.json --slots 3 --out result.json

Run a built-in synthetic interleaving/recomputation demo::

    python -m blocksolve demo
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import BlockSolveError
from .executor import SolverExecutor
from .system import BlockSystem


def _load_json(path: str) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _requests_from_data(data: dict[str, Any]) -> list[Any] | int | None:
    """Normalise the JSON ``requests`` field.

    Schema: a single integer is one block id; a list contains block ids
    (integers) and/or ``[block, local_row, rhs_column]`` triples.  A lone
    component must therefore be wrapped as ``[[b, r, c]]``.
    """
    req = data.get("requests")
    if req is None:
        return None
    if isinstance(req, int):
        return req
    if isinstance(req, list):
        return req
    raise ValueError(f"unsupported 'requests' value: {req!r}")


def _build_output(data: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    system = BlockSystem.from_dict(data)
    requests = _requests_from_data(data)
    slots = args.slots if args.slots is not None else data.get("slots")
    executor = SolverExecutor(system)

    if slots is None:
        solution = executor.solve(requests)
        return {
            "mode": "direct-unlimited",
            "solution": solution.to_dict(),
            "block_values": {
                str(b): [[str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}" for v in row]
                for row in mat]
                for b, mat in sorted(solution.block_values.items())
            },
        }

    method = args.method or data.get("method", "exact")
    plan = executor.plan(requests, int(slots), method=method)
    result = executor.run(plan, requests)
    output = plan.to_dict()
    output["solution"] = result.output_dict()
    output["trace_text"] = plan.trace_lines()
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m blocksolve",
        description="Exact rational block upper-triangular solver with slot-aware recomputation plans.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_solve = sub.add_parser("solve", help="solve a JSON system and optionally plan slots")
    p_solve.add_argument("input", help="path to the JSON input file")
    p_solve.add_argument("--slots", type=int, default=None, help="work-slot limit (enables planning)")
    p_solve.add_argument("--method", choices=["exact", "greedy"], default=None)
    p_solve.add_argument("--out", help="write JSON result to this path instead of stdout")
    p_solve.add_argument("--trace", action="store_true", help="print the human-readable trace to stderr")

    sub.add_parser("demo", help="run a built-in synthetic recomputation scenario")

    args = parser.parse_args(argv)

    if args.command == "demo":
        from .demo import run_demo

        run_demo()
        return 0

    try:
        data = _load_json(args.input)
        output = _build_output(data, args)
    except BlockSolveError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"input error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(output, ensure_ascii=False, indent=2, sort_keys=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(text)
    if args.trace and "trace_text" in output:
        print("\n".join(output["trace_text"]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
