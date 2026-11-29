"""Command-line demo: review one JSON scenario and print the report.

Usage:
    python3 -m indexguard.cli examples/two_sources_rest_day.json
    python3 -m indexguard.cli examples/two_sources_rest_day.json --json

The JSON format is documented in README.md.  Nothing is fetched: the scenario
file and the calendar it declares are the only inputs.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, List

from . import core


def _source_from_dict(spec: Dict[str, Any]) -> core.Source:
    kind = spec.get("kind")
    if kind == "days":
        return core.Days([core._dt.date.fromisoformat(d) for d in spec["dates"]])
    if kind == "between":
        return core.Between(
            core._dt.date.fromisoformat(spec["start"]),
            core._dt.date.fromisoformat(spec["end"]),
        )
    if kind == "weekdays":
        names = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
        return core.Weekdays(*(names[n] for n in spec["days"]))
    if kind == "quarter":
        return core.Months.quarter(int(spec["year"]), int(spec["quarter"]))
    if kind == "months":
        return core.Months(int(spec["year"]), spec["months"])
    raise core.BadConstraintError(f"unknown source kind {kind!r}")


def _schema_from_dict(spec: Dict[str, Any]) -> core.Schema:
    items = tuple(
        core.Item(i["id"], tuple(_source_from_dict(s) for s in i.get("sources", [])))
        for i in spec.get("items", [])
    )
    links = tuple(core.Link(*link) for link in spec.get("links", []))
    orders = tuple(core.Order(o["first"], o["second"]) for o in spec.get("orders", []))
    return core.Schema(spec.get("name", "scenario"), items, links, orders)


def load_scenario(path: str) -> tuple:
    with open(path, "r", encoding="utf-8") as fh:
        blob = json.load(fh)
    cal_spec = blob.get("calendar", {})
    cal = core.BusinessCalendar.from_mapping(
        {
            "regular": cal_spec.get("regular", []),
            "extra_working_days": cal_spec.get("extra_working_days", []),
        }
    )
    published = _schema_from_dict(blob["published"])
    proposed = _schema_from_dict(blob["proposed"]) if blob.get("proposed") else None
    return published, proposed, cal


def format_report(report: core.ReviewReport) -> str:
    lines: List[str] = []
    lo, hi = report.calendar_span
    lines.append(f"calendar: {lo} .. {hi} ({len(report.after.items)} items)")
    lines.append("")

    def dump(title: str, ev: core.Evaluation) -> None:
        lines.append(f"[{title}] {ev.schema_name}: "
                     + ("satisfiable" if ev.satisfiable else f"UNSAT ({ev.reason})"))
        for iid, item in ev.items.items():
            days = ", ".join(str(d) for d in item.candidates) or "-"
            lines.append(f"  {iid:14s} [{item.role:9s}] {item.count:3d}  {days}")
        lines.append("")

    dump("before", report.before)
    dump("after", report.after)

    lines.append("newly unique to a single business day:")
    if not report.newly_unique:
        lines.append("  (none)")
    for n in report.newly_unique:
        lines.append(
            f"  {n.item_id} -> {n.after_candidate}  "
            f"(was {n.before_count} candidate(s))"
        )
    lines.append("")

    if report.critical_sets:
        lines.append("critical (inclusion-minimal) supports:")
        for tid, cs in report.critical_sets.items():
            status = "verified" if cs.verified else "UNVERIFIED"
            lines.append(f"  {tid}: {status}; keep {list(cs.item_ids)}")
            for r in cs.removals:
                if r.item_id == tid:
                    continue
                lines.append(f"    drop {r.item_id}: {r.note}")
        lines.append("")

    unsat = report.unsat_notes()
    if unsat:
        lines.append("unsatisfiable systems:")
        for note in unsat:
            lines.append(f"  {note}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list) -> int:
    args = list(argv)
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    if len(args) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    published, proposed, cal = load_scenario(args[0])
    report = core.review(published, proposed, cal)
    if as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(format_report(report))
    return 0 if report.after.satisfiable else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
