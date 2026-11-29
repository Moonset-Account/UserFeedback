"""Command-line entry point: ``python -m evidence_recon <records.json>``.

Prints a JSON report: whether the joint record set is consistent, and, if not,
the minimal inconsistent core of weighing records plus the implicated hand-over
legs.  Use ``--event`` to also judge one exit-and-return event.

    python -m evidence_recon records.json --event BOX1 A L1 L2

All values are integers; no floating point is used anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys

from .analysis import check, evaluate_event
from .io import scenario_from_dict
from .models import ModelError


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="evidence_recon",
        description="Reconcile sealed-box gross-weight records against "
                    "invariant evidence masses.",
    )
    p.add_argument("records", help="path to a JSON record file")
    p.add_argument(
        "--event", nargs=4, metavar=("BOX", "ITEM", "OUT_LEG", "IN_LEG"),
        help="also judge whether a mass change at this exit/return is "
             "NECESSARY, POSSIBLE, or cannot be established",
    )
    return p


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        with open(args.records, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        scenario = scenario_from_dict(data)
    except (OSError, ValueError, ModelError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = check(scenario)
    result = {"check": report.to_dict()}
    if args.event:
        box, item, out_leg, in_leg = args.event
        try:
            verdict = evaluate_event(scenario, box, item, out_leg, in_leg)
            result["event"] = verdict.to_dict()
        except ModelError as exc:
            result["event"] = {"error": str(exc)}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if report.feasible else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
