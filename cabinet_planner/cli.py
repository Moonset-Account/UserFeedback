"""Command-line entry point: plan one JSON scenario and print a report.

Usage::

    python3 -m cabinet_planner.cli SCENARIO.json [--json] [--faults] [--table]

Exit codes: 0 planned, 1 unsatisfiable (start/target/middle), 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys

from .loads import LoadValueError
from .model import ScenarioError, load_scenario
from .planner import PlanResult, SearchStatus, plan
from .report import (
    format_fault_replay,
    format_headroom_table,
    format_plan,
    headroom_rows,
)


def _result_as_json(result: PlanResult) -> dict:
    payload: dict = {
        "status": result.status,
        "moves": len(result.moves),
        "explored": result.explored,
        "sequence": [
            {
                "slot": move.slot,
                "appliance": move.appliance,
                "end": move.end,
                "source": move.source,
                "destination": move.destination,
                "switched": move.switched,
            }
            for move in result.moves
        ],
        "headroom": headroom_rows(result),
        "diagnosis": list(result.diagnosis),
    }
    tightest = result.tightest()
    if tightest is not None:
        payload["tightest"] = {
            "slot": tightest.slot,
            "spare": str(tightest.spare),
            "feeder": tightest.feeder,
            "phase": tightest.phase,
            "situation": tightest.situation,
        }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cabinet_planner", description="Shortest safe re-wiring planner."
    )
    parser.add_argument("scenario", help="path to a scenario JSON file")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument(
        "--faults", action="store_true", help="replay every single-feeder fault per slot"
    )
    parser.add_argument(
        "--table", action="store_true", help="per-slot minimum-headroom table"
    )
    args = parser.parse_args(argv)

    try:
        scenario = load_scenario(args.scenario)
    except (ScenarioError, LoadValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    result = plan(scenario)

    if args.json:
        print(json.dumps(_result_as_json(result), indent=2, ensure_ascii=False))
    else:
        print(format_plan(result))
        if result.status == SearchStatus.OK and args.table:
            print()
            print(format_headroom_table(result))
        if result.status == SearchStatus.OK and args.faults:
            print()
            print(format_fault_replay(result))

    return 0 if result.status == SearchStatus.OK else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
