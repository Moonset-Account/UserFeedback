"""Command-line entry point: ``python -m regression_localizer``.

Input is JSON on stdin or in a file::

    {
      "commits": {"a": [], "b": ["a"], "c": ["b"]},
      "rerunnable": ["a", "b", "c"],
      "observations": [["c", "fail"], ["a", "pass"]]
    }

Output is a single JSON object describing the plan.  Exit codes: 0 when a
probe is recommended or the fault is already identified, 2 when the input is
inconsistent, 3 when the testable set cannot separate the candidates, and 1
when the input is malformed.
"""

from __future__ import annotations

import argparse
import json
import sys

from .graph import FAIL, PASS, CommitGraph
from .planner import Plan, plan_next


def load_input(payload: dict) -> tuple[CommitGraph, list[str], list[tuple[str, str]]]:
    if not isinstance(payload, dict):
        raise ValueError("input must be a JSON object")
    commits = payload.get("commits")
    if not isinstance(commits, dict) or not commits:
        raise ValueError("'commits' must be a non-empty object of commit -> parents")
    graph = CommitGraph.from_mapping(
        {name: list(parents) for name, parents in commits.items()}
    )
    rerunnable = payload.get("rerunnable", list(commits))
    if not isinstance(rerunnable, list):
        raise ValueError("'rerunnable' must be a list of commit names")
    raw = payload.get("observations", [])
    if isinstance(raw, dict):
        raw = [[commit, outcome] for commit, outcome in raw.items()]
    if not isinstance(raw, list):
        raise ValueError("'observations' must be a list of [commit, outcome] pairs")
    observations = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("each observation must be [commit, outcome]")
        observations.append((item[0], item[1]))
    return graph, rerunnable, observations


def plan_to_dict(plan: Plan) -> dict:
    return {
        "status": plan.status,
        "next_probe": plan.next_probe,
        "tied_probes": list(plan.tied_probes),
        "worst_case_runs": plan.worst_case_runs,
        "candidates": sorted(plan.candidates),
        "ambiguous_candidates": sorted(plan.ambiguous_candidates),
        "min_mismatches": plan.min_mismatches,
        "blame_counts": dict(sorted(plan.blame_counts.items())),
        "notes": list(plan.notes),
        "message": plan.describe(),
    }


EXIT_CODES = {
    "planned": 0,
    "identified": 0,
    "ambiguous": 3,
    "inconsistent": 2,
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="regression_localizer",
        description="Plan the next CI rerun that localises a regression.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="JSON input file; omit to read from stdin",
    )
    parser.add_argument(
        "--apply",
        nargs=2,
        metavar=("COMMIT", "OUTCOME"),
        help="append a result before planning (outcome: pass or fail)",
    )
    args = parser.parse_args(argv)

    try:
        if args.path:
            with open(args.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        else:
            payload = json.load(sys.stdin)
        graph, rerunnable, observations = load_input(payload)
        if args.apply:
            commit, outcome = args.apply
            if outcome not in (FAIL, PASS):
                raise ValueError("--apply outcome must be 'pass' or 'fail'")
            if commit not in graph:
                raise ValueError(f"unknown commit {commit!r}")
            observations.append((commit, outcome))
        plan = plan_next(graph, rerunnable, observations)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "message": str(error)}))
        return 1

    print(json.dumps(plan_to_dict(plan), indent=2))
    return EXIT_CODES[plan.status]


if __name__ == "__main__":
    raise SystemExit(main())
