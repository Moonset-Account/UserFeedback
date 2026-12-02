"""Command-line demo for the built-in synthetic forensic samples."""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from . import __version__
from .review import ReviewReport, verify_report_against_points
from .samples import ForensicSample, all_samples, coplanar_sample, offplane_mirror_sample, offplane_preserved_sample


SAMPLE_BY_KEY = {
    "coplanar": coplanar_sample,
    "coplanar-ambiguous": coplanar_sample,
    "offplane-mirror": offplane_mirror_sample,
    "offplane-preserved": offplane_preserved_sample,
}


def _format_report(sample: ForensicSample, report: ReviewReport, problems: Sequence[str]) -> str:
    lines = [
        f"[{sample.key}] {sample.title}",
        f"  expected direction: {sample.expected_direction}; reported: {report.direction}",
        f"  required matches: {report.required_matches}",
        f"  verification problems: {problems if problems else 'none'}",
    ]
    for result in (report.preserved, report.mirrored):
        transform = result.transform
        if transform is None:
            lines.append(f"  {result.chirality:<9}: 0 pairs")
            continue
        lines.append(
            f"  {result.chirality:<9}: {result.matched_count} pairs; "
            f"scale={transform.scale}; translation={tuple(str(v) for v in transform.translation)}"
        )
        lines.append(
            f"    axis_map perm={transform.axis_map.perm}, signs={transform.axis_map.signs}, "
            f"det={transform.determinant}"
        )
        lines.append(
            "    pairs: "
            + ", ".join(
                f"{m.label}:A[{m.a_index}]->B[{m.b_index}] err={tuple(str(e) for e in m.absolute_errors)}"
                for m in result.matches
            )
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m forensic_review",
        description="Run the local synthetic landmark review samples.",
    )
    parser.add_argument("--version", action="version", version=f"forensic-review {__version__}")
    parser.add_argument(
        "--sample",
        choices=("all", "coplanar", "offplane-mirror", "offplane-preserved"),
        default="all",
        help="built-in sample to run (default: all)",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)

    if args.sample == "all":
        samples = all_samples()
    else:
        samples = (SAMPLE_BY_KEY[args.sample](),)

    payload: list[dict[str, object]] = []
    ok = True
    for sample in samples:
        report = sample.review()
        problems = verify_report_against_points(report, sample.points_a, sample.points_b)
        ok = ok and not problems and report.direction == sample.expected_direction
        payload.append(
            {
                "sample": sample.key,
                "expected_direction": sample.expected_direction,
                "verification_problems": problems,
                "report": report.to_dict(),
            }
        )
        if not args.json:
            print(_format_report(sample, report, problems))
            print()

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
