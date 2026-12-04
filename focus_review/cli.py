"""Command line interface: review a JSON input file and print the report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .model import ReviewInput
from .solver import review


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m focus_review",
        description="Review original-photo to shutter attribution with shared backlash.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_review = sub.add_parser("review", help="Run the review on a JSON input file")
    p_review.add_argument("input", type=Path, help="Path to the review input JSON")
    p_review.add_argument(
        "--output", "-o", type=Path, default=None, help="Write JSON report here (default: stdout)"
    )
    p_review.add_argument(
        "--summary", action="store_true", help="Print a compact human summary instead of JSON"
    )
    return parser


def _summary(result) -> str:
    lines = [
        f"feasible: {result.feasible}",
        f"feasible gap widths: {list(result.feasible_widths)}",
        f"legal matching shapes: {result.solution_shape_count}; "
        f"concrete start interpretations: {result.interpretation_count}",
    ]
    if result.order_review is not None:
        orv = result.order_review
        lines.append(
            "input photo order matches canonical chronology: "
            f"{orv.input_order_matches_canonical}; "
            f"compatible with some legal interpretation: "
            f"{orv.input_order_compatible_with_any_legal}"
        )
        for entry in orv.canonical_sequence:
            lines.append(
                f"  chrono {entry.shutter_id:>4} t={entry.shutter_time:<8} "
                f"photo={entry.photo_id:<6} lens={entry.lens_position}"
            )
    for attr in result.attributions:
        tag = "UNIQUE" if attr.unique else "AMBIGUOUS"
        lines.append(
            f"[{tag}] {attr.photo_id}: possible={list(attr.possible_shutters)}"
        )
        for sid, reason in attr.elimination_reasons.items():
            lines.append(f"    excluded {sid}: {reason}")
    for diag in result.diagnostics:
        lines.append(f"diagnostic: {diag}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    inp = ReviewInput.from_dict(data)
    result = review(inp)

    if args.summary:
        print(_summary(result))
        return 0 if result.feasible else 2

    report = json.dumps(result.to_dict(), indent=2, ensure_ascii=False, default=str)
    if args.output is not None:
        args.output.write_text(report + "\n", encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        print(report)
    return 0 if result.feasible else 2


if __name__ == "__main__":
    raise SystemExit(main())
