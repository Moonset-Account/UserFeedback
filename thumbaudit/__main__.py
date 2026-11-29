"""Offline acceptance CLI.

Usage::

    python3 -m thumbaudit run examples/shared_desk_logout.json
    python3 -m thumbaudit run examples/shared_desk_logout.json --json
    python3 -m thumbaudit verify examples/shared_desk_logout.json

Exit status: 0 = clean, 1 = leaks / acceptance failures, 2 = bad scenario.
No network access, no external processes, no credentials.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .errors import AuditValidationError, ScenarioFormatError
from .replay import replay
from .report import render_report, result_to_json

DEFAULT_REQUIRED_VISIBLE = (
    # After the user switch at tick 8 Alice's tax cache must only ever show
    # its de-sensitised replacement.
    ("task_switcher", "taxes", 9, "alice_taxes_blur"),
    ("recent_files", "taxes", 9, "alice_taxes_blur"),
    # Bob's permitted payroll thumbnail is still displayable during his grant.
    ("task_switcher", "payroll", 12, "bob_payroll"),
    ("recent_files", "payroll", 19, "bob_payroll"),
)
DEFAULT_REQUIRED_HIDDEN = (
    # Outside the grant interval the restricted thumbnail must be hidden.
    ("task_switcher", "payroll", 20),
    # A locked screen shows nothing.
    ("task_switcher", "payroll", 21),
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="thumbaudit",
        description="Replay a synthetic shared-workstation thumbnail scenario offline.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="replay and print the timeline/leak report")
    run.add_argument("scenario", type=Path)
    run.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    check = sub.add_parser(
        "verify", help="replay and enforce the built-in acceptance expectations"
    )
    check.add_argument("scenario", type=Path)
    check.add_argument(
        "--expect-leaks",
        action="store_true",
        help="do not fail when a cross-session leak is present",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    from .scenario import load_scenario
    from .verify import verify

    try:
        scenario = load_scenario(args.scenario)
    except (ScenarioFormatError, AuditValidationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "run":
        result = replay(scenario)
        if args.json:
            print(result_to_json(result))
        else:
            print(render_report(result), end="")
        return 1 if result.leaks else 0

    outcome = verify(
        scenario,
        expect_no_leaks=not args.expect_leaks,
        required_visible=DEFAULT_REQUIRED_VISIBLE,
        required_hidden=DEFAULT_REQUIRED_HIDDEN,
    )
    if outcome.ok:
        print(f"PASS: {scenario.name} ({len(outcome.result.observations)} observations)")
        return 0
    print(f"FAIL: {scenario.name}", file=sys.stderr)
    for failure in outcome.failures:
        print(f"  {failure}", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
