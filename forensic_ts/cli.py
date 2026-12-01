"""Command-line demo: ``python3 -m forensic_ts demo`` runs synthetic scenarios."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .api import solve_batch
from .synthetic import all_scenarios


def scenario_payload(scenario, result) -> dict:
    return {
        "scenario": scenario.name,
        "description": scenario.description,
        "consistent": result.consistent,
        "result": result.to_dict(),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m forensic_ts",
        description="电子证物时间戳同次复制检验库（本地合成演示）",
    )
    sub = parser.add_subparsers(dest="command")
    demo = sub.add_parser("demo", help="运行全部本地合成场景")
    demo.add_argument("--json", action="store_true", help="输出 JSON（多场景为数组）")
    demo.add_argument("--scenario", default=None, help="只运行指定场景名")
    args = parser.parse_args(argv)

    if args.command in (None, "demo"):
        scenarios = all_scenarios()
        if args.scenario:
            scenarios = [s for s in scenarios if s.name == args.scenario]
            if not scenarios:
                print(f"unknown scenario {args.scenario!r}", file=sys.stderr)
                return 1

        solved = [(sc, solve_batch(sc.batch)) for sc in scenarios]
        any_conflict = any(not r.consistent for _sc, r in solved)
        rc = 2 if any_conflict else 0

        if args.json:
            payloads = [scenario_payload(sc, r) for sc, r in solved]
            if len(payloads) == 1:
                print(json.dumps(payloads[0], ensure_ascii=False, indent=2, default=str))
            else:
                print(json.dumps(payloads, ensure_ascii=False, indent=2, default=str))
            return rc

        for sc, result in solved:
            print("=" * 78)
            print(f"场景: {sc.name} — {sc.description}")
            print("-" * 78)
            print(result.summary())
            print()
        return rc

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
