"""Command line entry point: ``python -m matrix_chain_planner [demo]``.

Runs the canonical remote-view trap with a cap of 45 and prints the chosen
plan plus its segment-by-segment buffer table.  Use ``--cap N`` to change
the cap and ``--all`` to also print the infeasible cap-44 diagnosis.
"""

from __future__ import annotations

import argparse
import sys

from .planner import find_plan
from .scenarios import remote_view_trap_request


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m matrix_chain_planner")
    parser.add_argument("--cap", type=int, default=45, help="memory cap in elements")
    parser.add_argument("--show-infeasible", action="store_true",
                        help="also evaluate the cap=44 (infeasible) variant")
    args = parser.parse_args(argv)

    request = remote_view_trap_request(memory_cap=args.cap)
    result = find_plan(request)
    print(result.diagnostics)
    if result.plan is None:
        print(result.diagnostics, file=sys.stderr)
        return 1
    print(result.plan.render())

    # Self-check the invariant the demo is built around.
    table_ok = result.plan.memory_table.replay().matches(result.plan.memory_table)
    print(f"memory table replay consistent: {table_ok}")
    if not table_ok:
        return 2

    if args.show_infeasible or args.cap == 45:
        bad = find_plan(remote_view_trap_request(memory_cap=args.cap - 1))
        print(f"cap={args.cap - 1} -> status={bad.status}; {bad.diagnostics}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
