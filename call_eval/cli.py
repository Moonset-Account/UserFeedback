"""Command line interface for ``call_eval``.

Usage::

    python3 -m call_eval demo
    python3 -m call_eval eval spec.json [--plan NAME] [--method dp|enumerate] [--json]
    python3 -m call_eval compare spec.json --a NAME --b NAME [--method dp|enumerate]

The CLI is offline and reads only the local JSON spec passed as an argument.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .engine import compare_plans, evaluate
from .io import load_spec
from .scenarios import demo_text


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m call_eval",
        description="Exact cumulative probability of assembling two distinct "
        "role-covering people within the time window.",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("demo", help="print the built-in synthetic two-plan comparison")

    p_eval = sub.add_parser("eval", help="evaluate one or all plans in a JSON spec")
    p_eval.add_argument("spec", help="path to the JSON specification")
    p_eval.add_argument("--plan", help="plan name (required if the spec has several)")
    p_eval.add_argument(
        "--method", choices=("dp", "enumerate"), default="dp",
        help="exact engine (default: aggregated minute DP)",
    )
    p_eval.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p_cmp = sub.add_parser("compare", help="compare two named plans in one JSON spec")
    p_cmp.add_argument("spec", help="path to the JSON specification")
    p_cmp.add_argument("--a", required=True, help="name of plan A")
    p_cmp.add_argument("--b", required=True, help="name of plan B")
    p_cmp.add_argument(
        "--method", choices=("dp", "enumerate"), default="dp",
        help="exact engine (default: aggregated minute DP)",
    )
    p_cmp.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "demo":
        print(demo_text())
        return 0

    if args.command in ("eval", "compare"):
        spec = load_spec(Path(args.spec))

        if args.command == "eval":
            if args.plan:
                scenario = spec.scenario(args.plan)
                result = evaluate(scenario, method=args.method)
                if args.json:
                    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
                else:
                    print(result.table())
                return 0
            if args.json:
                payload = {
                    name: evaluate(spec.scenario(name), method=args.method).to_dict()
                    for name in spec.plans
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                for name in spec.plans:
                    print(evaluate(spec.scenario(name), method=args.method).table())
                    print()
            return 0

        # compare
        scn_a = spec.scenario(args.a)
        scn_b = spec.scenario(args.b)
        comparison = compare_plans(
            scn_a.plan, scn_b.plan,
            members=spec.members,
            delays=spec.delays,
            switches=spec.switches,
            horizon=spec.horizon,
            required_roles=spec.required_roles,
            basis=spec.basis,
            default_delay=spec.default_delay,
            method=args.method,
            name_a=args.a,
            name_b=args.b,
        )
        if args.json:
            print(json.dumps(comparison.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(comparison.table())
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
