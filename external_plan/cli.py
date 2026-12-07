"""Command line entry point: ``python -m external_plan.cli plan spec.json``.

The JSON spec has the shape::

    {
      "fan_in": 4,
      "temp_peak_bytes": 65536,
      "runs": [
        {"id": "r0", "counts": {"1": 12, "7": 3}, "size_bytes": null},
        ...
      ]
    }

Integer-like JSON object keys are decoded as int keys; other keys stay strings.
Use ``--out plan.json`` to write the full plan, otherwise print a human-readable
summary plus the audit result.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .planner import plan_merges
from .verify import recompute_plan


def coerce_key(key: str) -> Any:
    try:
        return int(key)
    except (TypeError, ValueError):
        return key


def load_spec(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        spec = json.load(fh)
    runs = []
    for raw in spec.get("runs", []):
        counts = {coerce_key(k): int(v) for k, v in raw["counts"].items()}
        runs.append(
            {
                "id": raw.get("id") or raw.get("run_id"),
                "counts": counts,
                "size_bytes": raw.get("size_bytes"),
            }
        )
    return {
        "fan_in": int(spec.get("fan_in", 2)),
        "temp_peak_bytes": spec.get("temp_peak_bytes"),
        "runs": runs,
    }


def format_summary(plan: Any, audit_ok: bool) -> str:
    lines = [
        f"runs={len(plan.runs)} fan_in={plan.fan_in} "
        f"peak_limit={plan.temp_peak_bytes}",
        f"total_read={plan.total_read_bytes} B  "
        f"total_write={plan.total_write_bytes} B  "
        f"total_bytes={plan.total_bytes} B",
        f"observed_temp_peak={plan.peak_temp_bytes} B  "
        f"initial_temp={plan.initial_temp_bytes} B  "
        f"audit={'OK' if audit_ok else 'FAILED'}",
        f"final_distinct_keys={len(plan.final_counts)}",
        "steps:",
    ]
    for s in plan.steps:
        lines.append(
            f"  #{s.seq} {s.kind:11s} k={s.fan_in_used} "
            f"in=[{', '.join(s.input_ids)}] -> {s.output_id} "
            f"read={s.read_bytes} write={s.write_bytes} "
            f"peak={s.temp_peak_bytes} after={s.space_after_bytes}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="external_plan")
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="compute the optimal merge plan")
    p_plan.add_argument("spec", help="path to JSON spec")
    p_plan.add_argument("--out", help="write full plan JSON to this path")
    p_plan.add_argument(
        "--no-audit", action="store_true", help="skip independent recomputation"
    )

    args = parser.parse_args(argv)
    if args.command != "plan":  # pragma: no cover
        parser.error(f"unknown command {args.command!r}")

    spec = load_spec(args.spec)
    plan = plan_merges(
        spec["runs"],
        fan_in=spec["fan_in"],
        temp_peak_bytes=spec["temp_peak_bytes"],
    )
    report = (
        recompute_plan(
            plan,
            fan_in=spec["fan_in"],
            temp_peak_bytes=spec["temp_peak_bytes"],
        )
        if not args.no_audit
        else None
    )

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(plan.to_dict(), fh, indent=2, sort_keys=False)
            fh.write("\n")

    print(format_summary(plan, report.ok if report else True))
    if report and not report.ok:
        print("AUDIT ERRORS:", file=sys.stderr)
        for err in report.errors:
            print(f"  - {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
