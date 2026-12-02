#!/usr/bin/env python3
"""Runnable synthetic demonstration for mixing_authorization.

Run from the workspace root:

    python3 examples/demo_authorization.py

The script uses only the Python standard library and the local package.  It
prints the exact publication contract for the two-microphone subtraction case
and for a rational switch boundary between sample cells.
"""

from __future__ import annotations

import json
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mixing_authorization import authorize, authorize_mix  # noqa: E402
from mixing_authorization.model import MixSegment  # noqa: E402


def demo_two_microphones() -> dict:
    report = authorize_mix(
        matrix=((1, 0), (0, 1)),
        allowed=((1, -1),),
        requests=[
            {"id": "mic_one_alone", "combination": (1, 0)},
            {"id": "mic_two_alone", "combination": (0, 1)},
            {"id": "permitted_subtraction", "combination": (1, -1)},
        ],
    )
    return {
        "title": "two mics alone are non-compliant; subtraction is licensed",
        "published": report.publication_plan()["published_channels"],
        "permission_denied": report.publication_plan()["permission_denied_requests"],
        "remix_safe": report.remix_safety.safe,
    }


def demo_fractional_boundary() -> dict:
    segments = [
        MixSegment(
            id="old_gear",
            matrix=((1, 0), (0, 1)),
            start=0,
            end=Fraction(7, 3),
        ),
        MixSegment(
            id="new_gear",
            matrix=((2, 0), (0, 2)),
            start=Fraction(7, 3),
            end=10,
        ),
    ]
    report = authorize(
        requests=[{"id": "crossing", "combination": (1, -1)}],
        allowed=((1, 0), (0, 1)),
        segments=segments,
        sample_count=5,
    )
    verdict = report.verdict("crossing")
    return {
        "title": "boundary 7/3 lies between samples 2 and 3",
        "publishable": verdict.publishable,
        "coefficients_by_segment": verdict.to_data()["coefficients_by_segment"],
        "boundary_gate": verdict.to_data()["boundary_gates"][0],
    }


def main() -> None:
    output = {
        "two_microphones": demo_two_microphones(),
        "fractional_boundary": demo_fractional_boundary(),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
