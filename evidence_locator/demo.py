"""Command-line demo for the evidence locator.

Usage::

    python3 -m evidence_locator.demo

Analyses a small synthetic record and prints the verdict, the per-pulse
localisation, and every admissible position pair with its channel explanation.
"""

from __future__ import annotations

import json

import evidence_locator as el


def build_demo():
    """The joint-exclusion scenario from the task, in region language."""
    sensors = [
        {"name": "S1", "offset_lo": 0, "offset_hi": 3},
        {"name": "S2", "offset_lo": 0, "offset_hi": 3},
        {"name": "S3", "offset_lo": 0, "offset_hi": 3},
    ]
    positions = [
        {"name": "P1", "region": "R"},
        {"name": "P2", "region": "R"},
        {"name": "P3", "region": "R"},
    ]
    durations = {
        "P1": {"direct": {"S1": 8, "S2": 2, "S3": 3},
               "reflection": {"S1": 11, "S2": 7, "S3": 7}},
        "P2": {"direct": {"S1": 7, "S2": 7, "S3": 11},
               "reflection": {"S1": 9, "S2": 11, "S3": 12}},
        "P3": {"direct": {"S1": 7, "S2": 9, "S3": 5},
               "reflection": {"S1": 8, "S2": 13, "S3": 7}},
    }
    pulses = [
        {"windows": {"S1": (30, 30), "S2": (30, 31), "S3": (26, 26)},
         "label": "A"},
        {"windows": {"S1": (14, 15), "S2": (10, 11), "S3": (16, 16)},
         "label": "B"},
    ]
    return sensors, positions, durations, pulses


def main() -> None:
    sensors, positions, durations, pulses = build_demo()
    problem = el.build_problem(sensors, positions, durations, pulses)
    analysis = el.analyse(problem)

    print("status:", analysis.status)
    print("reason:", analysis.reason)
    print("pulse A alone at:", analysis.alone_positions["A"])
    print("pulse B alone at:", analysis.alone_positions["B"])
    print("common regions:", analysis.common_regions)
    print("only ruled out when joined:", analysis.only_when_joint)
    print()
    print("admissible position pairs (A position, B position):")
    print(json.dumps([p.as_dict() for p in analysis.possible_pairs],
                     indent=2, ensure_ascii=False))
    print()
    for pair in analysis.possible_pairs:
        el.verify_explanation(problem, pair.explanation)
    print("all witnesses re-audited against raw windows: OK")


if __name__ == "__main__":
    main()
