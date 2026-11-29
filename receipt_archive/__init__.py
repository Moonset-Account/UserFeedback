"""Offline archive checker for multi-book receipt hand-over ledgers.

Public entry points:

* :func:`build_archive` - validate a parsed manifest into a model;
* :func:`analyse` - possible pages, forced relations, conflicts;
* :func:`pairings_for_claim` - legal pairings for one claim;
* :func:`check_manifest` / :func:`check_file` / :func:`main`.

The module makes no network calls and reads only the file it is given.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ArchiveError, ParseError
from .model import (
    Archive,
    Book,
    Confirmed,
    Page,
    PageKey,
    Receipt,
    Transition,
    build_archive,
    format_key,
    page_key,
    parse_page_key,
)
from .solver import (
    Candidate,
    CheckReport,
    Conflict,
    MAX_PAIRINGS_DEFAULT,
    analyse,
    pairings_for_claim,
    windows_overlap,
)

__all__ = [
    "ArchiveError",
    "ParseError",
    "Archive",
    "Book",
    "Page",
    "PageKey",
    "Receipt",
    "Confirmed",
    "Transition",
    "Candidate",
    "Conflict",
    "CheckReport",
    "MAX_PAIRINGS_DEFAULT",
    "build_archive",
    "analyse",
    "pairings_for_claim",
    "windows_overlap",
    "check_manifest",
    "check_file",
    "render_text",
    "format_key",
    "page_key",
    "parse_page_key",
]


def check_manifest(
    manifest: Any, *, pattern_mode: str = "overlap", include_pairings: bool = False
) -> CheckReport:
    """Validate ``manifest`` (a parsed JSON object) and check it."""

    archive = build_archive(manifest, pattern_mode=pattern_mode)
    return analyse(archive, include_pairings=include_pairings)


def check_file(
    path: str | Path, *, pattern_mode: str = "overlap", include_pairings: bool = False
) -> CheckReport:
    """Read a JSON manifest from ``path`` and check it."""

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return check_manifest(data, pattern_mode=pattern_mode, include_pairings=include_pairings)


def render_text(report: CheckReport) -> str:
    """Human-readable summary of a report."""

    lines: list[str] = [f"pattern mode: {report.pattern_mode}", f"feasible: {report.feasible}"]
    if report.warnings:
        lines.append("warnings:")
        lines.extend(f"  - {w}" for w in report.warnings)
    if report.feasible:
        lines.append("possible pages per receipt:")
        for rid in sorted(report.candidates):
            pages = report.possible_pages(rid)
            lines.append(f"  {rid}: {', '.join(pages) if pages else '(none)'}")
        forced = report.forced_relations()
        if forced:
            lines.append("holds in every legal pairing:")
            lines.extend(f"  {rid} -> {page}" for rid, page in sorted(forced.items()))
        else:
            lines.append("holds in every legal pairing: (none)")
        if report.pairings is not None:
            lines.append(f"legal pairings listed: {len(report.pairings)}")
            for pairing in report.pairings:
                joined = ", ".join(
                    f"{rid}={format_key(key)}" for rid, key in sorted(pairing.items())
                )
                lines.append(f"  {joined}")
            if report.pairings_truncated:
                lines.append("  (truncated at the listing limit)")
    else:
        lines.append("conflicts:")
        for conflict in report.conflicts:
            pages = [format_key(k) for k in conflict.available_pages]
            lines.append(
                f"  receipts {list(conflict.receipts)} have only {pages} "
                f"available ({conflict.reason})"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="receipt-archive",
        description="Offline archive checker for receipt hand-over ledgers.",
    )
    parser.add_argument("manifest", help="path to the JSON manifest")
    parser.add_argument(
        "--pattern-mode",
        choices=("overlap", "strict"),
        default="overlap",
        help="overlap: pattern is a contiguous run; strict: whole page (default: overlap)",
    )
    parser.add_argument(
        "--pairings", action="store_true", help="also list legal pairings (capped)"
    )
    parser.add_argument("--max-pairings", type=int, default=MAX_PAIRINGS_DEFAULT)
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args(argv)

    try:
        report = check_file(
            args.manifest, pattern_mode=args.pattern_mode, include_pairings=args.pairings
        )
    except (ArchiveError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(render_text(report))
    return 0 if report.feasible else 1
