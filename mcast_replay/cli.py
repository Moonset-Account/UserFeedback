"""Command line interface for the multicast replay bench.

Examples
--------
``python -m mcast_replay demo``
    Replay the built-in shared-segment prune-override scenario and print the
    human-readable trace.

``python -m mcast_replay run examples/race_join_first.json``
    Replay a JSON scenario and print the text trace.

``python -m mcast_replay run examples/race_expiry_first.json --json``
    Print the trace as JSON Lines.

``python -m mcast_replay list``
    List the built-in synthetic scenarios.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .engine import load_scenario, run_scenario
from .scenarios import SCENARIO_BUILDERS, build_demo_scenario


def _print_result(result, as_json: bool, out_path: str | None) -> None:
    text = result.trace.to_jsonl() if as_json else result.trace.to_text()
    if out_path:
        Path(out_path).write_text(text + "\n", encoding="utf-8")
        print(f"trace written to {out_path} ({len(result.trace.records)} records)")
        return
    print(text)
    if not as_json:
        print(
            f"\n# {len(result.trace.forwards)} forward record(s), "
            f"{len(result.trace.outgoing_controls)} outgoing control message(s), "
            f"{len(result.trace.drops)} drop record(s)"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m mcast_replay",
        description="Replay a source-based multicast distribution tree.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="replay a JSON scenario file")
    p_run.add_argument("scenario", help="path to a scenario JSON file")
    p_run.add_argument("--json", action="store_true", help="emit JSONL trace")
    p_run.add_argument("--out", help="write trace to this file instead of stdout")

    p_demo = sub.add_parser("demo", help="run the built-in override demo")
    p_demo.add_argument("--json", action="store_true", help="emit JSONL trace")
    p_demo.add_argument("--out", help="write trace to this file instead of stdout")

    p_list = sub.add_parser("list", help="list built-in scenarios")

    p_builtin = sub.add_parser("builtin", help="run a built-in scenario by name")
    p_builtin.add_argument("name", choices=sorted(SCENARIO_BUILDERS))
    p_builtin.add_argument("--json", action="store_true")
    p_builtin.add_argument("--out")

    args = parser.parse_args(argv)

    if args.cmd == "list":
        for name, builder in sorted(SCENARIO_BUILDERS.items()):
            sc = builder()
            print(f"{name:18s} {sc.get('description', sc.get('name', ''))}")
        return 0

    if args.cmd == "demo":
        result = run_scenario(build_demo_scenario())
        _print_result(result, args.json, args.out)
        return 0

    if args.cmd == "builtin":
        result = run_scenario(SCENARIO_BUILDERS[args.name]())
        _print_result(result, args.json, args.out)
        return 0

    if args.cmd == "run":
        scenario = load_scenario(args.scenario)
        result = run_scenario(scenario)
        _print_result(result, args.json, args.out)
        return 0

    parser.error(f"unknown command {args.cmd!r}")
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
