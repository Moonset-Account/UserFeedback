"""Command line interface for duty-plan verification.

Usage::

    python3 -m spareparts_duty verify scenario.json
    python3 -m spareparts_duty ledger scenario.json --at 12
    python3 -m spareparts_duty validate scenario.json

Exit codes: ``0`` when every window is covered (or validation succeeds),
``1`` when a window is short (or validation fails), ``2`` on usage errors.
"""

from __future__ import annotations

import argparse
import json
import sys

from .engine import ledger_claims_at, parts_on_hand_at, verify
from .errors import ScenarioError
from .loader import load_scenario
from .results import format_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spareparts_duty",
        description="Verify multi-site shared cold-spare duty plans.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    verify_parser = sub.add_parser("verify", help="verify every service window")
    verify_parser.add_argument("scenario", help="path to a scenario JSON file")
    verify_parser.add_argument(
        "--json", action="store_true", help="emit a machine-readable report"
    )

    ledger_parser = sub.add_parser(
        "ledger", help="show per-site ledger claims and actual availability"
    )
    ledger_parser.add_argument("scenario", help="path to a scenario JSON file")
    ledger_parser.add_argument(
        "--at", type=int, required=True, help="instant (integer hours)"
    )

    validate_parser = sub.add_parser("validate", help="validate a scenario file")
    validate_parser.add_argument("scenario", help="path to a scenario JSON file")
    return parser


def _report_to_dict(report) -> dict:
    return {
        "fully_covered": report.fully_covered,
        "windows": [
            {
                "window_id": window.window_id,
                "start": window.start,
                "end": window.end,
                "covered": window.covered,
                "total_required": window.total_required,
                "total_covered": window.total_covered,
                "earliest_recoverable_at": window.earliest_recoverable_at,
                "areas": [
                    {
                        "area_id": area.area_id,
                        "required": area.required,
                        "covered": area.covered,
                        "shortfall": area.shortfall,
                        "missing_positions": list(area.missing_positions),
                        "earliest_recoverable_at": area.earliest_recoverable_at,
                        "assigned": [
                            {
                                "part_id": assigned.part_id,
                                "supplier": assigned.supplier,
                                "lead_time": assigned.lead_time,
                                "ready_at": assigned.ready_at,
                                "via_borrow": assigned.via_borrow,
                            }
                            for assigned in area.assigned
                        ],
                        "excluded": [
                            {
                                "part_id": excluded.part_id,
                                "reason": excluded.reason,
                                "detail": excluded.detail,
                                "earliest_ready": excluded.earliest_ready,
                            }
                            for excluded in area.excluded
                        ],
                    }
                    for area in window.areas
                ],
            }
            for window in report.windows
        ],
        "notes": list(report.notes),
    }


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        scenario = load_scenario(args.scenario)
    except (OSError, ScenarioError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "validate":
            from .validation import validate

            validate(scenario)
            print(f"ok: {args.scenario} is a valid scenario")
            return 0

        if args.command == "ledger":
            actual = parts_on_hand_at(scenario, args.at)
            claims = ledger_claims_at(scenario, args.at)
            output = {
                "at": args.at,
                "immediately_available": actual,
                "ledger_claims": claims,
            }
            print(json.dumps(output, indent=2, sort_keys=True))
            return 0

        report = verify(scenario)
        if args.json:
            print(json.dumps(_report_to_dict(report), indent=2, sort_keys=True))
        else:
            print(format_report(report))
        return 0 if report.fully_covered else 1
    except ScenarioError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
