#!/usr/bin/env python3
"""Local synthetic-data validation for the focus_review module.

Runs hand-computed backlash checks and end-to-end review assertions on the
built-in synthetic rolls.  This script uses only the Python standard library
and the local package; it never touches the network or any real evidence.

Usage:
    python3 scripts/validate_synthetic.py
    python3 scripts/validate_synthetic.py --write-example examples/sample_roll.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from focus_review.backlash import hand_check, recompute_lens_trajectory  # noqa: E402
from focus_review.scenarios import (  # noqa: E402
    DOUBLE_SHORT_TRUTH,
    MASTER_TRUTH,
    build_ambiguous_roll,
    build_double_short_roll,
    build_master_roll,
)
from focus_review.solver import review  # noqa: E402


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.lines: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        status = "PASS" if condition else "FAIL"
        if condition:
            self.passed += 1
        else:
            self.failed += 1
        line = f"[{status}] {name}" + (f" -- {detail}" if detail else "")
        self.lines.append(line)
        print(line)

    def section(self, title: str) -> None:
        print(f"\n=== {title} ===")


def validate_backlash(report: Report) -> None:
    report.section("1. Backlash integrator against hand-computed traces")

    trace = hand_check([1] * 3 + [-1] * 4, width=5, start_position=100, initial_gap=0)
    report.check(
        "double short reversals reuse partial gap (F+3, B-4, w=5)",
        trace == DOUBLE_SHORT_TRUTH["pulse_trace"],
        f"final (m,x,g)={trace[-1]} expected (-1,99,0)",
    )

    naive_x = 100  # reset-per-reversal oracle: B-4 < w=5 => no lens motion
    report.check(
        "naive reset-per-reversal model is demonstrably wrong here",
        naive_x != trace[-1][1],
        f"naive x={naive_x} vs persistent-gap x={trace[-1][1]}",
    )

    trace2 = hand_check(
        [1, 1, 1, -1, -1, 1, 1, 1, 1], width=4, start_position=100, initial_gap=0
    )
    report.check(
        "phase persists through three short runs until gap completes",
        trace2[-1] == (5, 101, 4),
        f"final={trace2[-1]}",
    )

    full = hand_check([1] * 5 + [-1] * 5, width=4, start_position=10, initial_gap=0)
    report.check(
        "full reversal charges exactly w dead steps each side",
        full[4] == (4, 10, 4) and full[5] == (5, 11, 4) and full[-1] == (0, 10, 0),
        f"key rows={full[4]},{full[5]},{full[-1]}",
    )


def validate_double_short(report: Report) -> None:
    report.section("2. Decisive double-short roll end-to-end")

    inp = build_double_short_roll()
    result = review(inp)
    pa, pb = result.attribution("P_A"), result.attribution("P_B")
    report.check("fixed interpretation is feasible", result.feasible, result.diagnostics)
    report.check("single shared width w=5", result.feasible_widths == (5,), str(result.feasible_widths))
    report.check("P_A uniquely -> S_A", pa.unique and pa.possible_shutters == ("S_A",))
    report.check("P_B uniquely -> S_B", pb.unique and pb.possible_shutters == ("S_B",))
    traj = pa.trajectory
    report.check(
        "attached trajectory gives hand positions 100/99",
        traj is not None
        and traj.shutter_position("S_A") == 100
        and traj.shutter_position("S_B") == 99,
    )
    if traj is not None:
        recomputed = recompute_lens_trajectory(
            inp.steps, traj.width, traj.start_position, traj.initial_gap, inp.shutters
        )
        report.check("trajectory recomputes exactly from stored parameters", recomputed == traj)

    enum_result = review(build_double_short_roll(enumerate_phase=True))
    report.check(
        "phase/width enumeration still yields the same unique attribution",
        enum_result.feasible
        and enum_result.attribution("P_A").possible_shutters == ("S_A",)
        and enum_result.attribution("P_B").possible_shutters == ("S_B",)
        and enum_result.solution_shape_count == 6,
        f"widths={enum_result.feasible_widths} shapes={enum_result.solution_shape_count}",
    )


def validate_master(report: Report) -> None:
    report.section("3. Rich interleaved 7-photo roll with global width sharing")
    inp = build_master_roll()
    result = review(inp)
    report.check("master roll feasible", result.feasible, "; ".join(result.diagnostics))
    report.check(
        "all candidate widths (3,4,5,6) joint constraints leave only w=5",
        result.feasible_widths == (5,),
        str(result.feasible_widths),
    )
    report.check(
        "four legal shapes (truth + independent S3/S4 and S5/S6 swaps)",
        result.solution_shape_count == 4,
        f"shapes={result.solution_shape_count}",
    )
    for sid, pos in MASTER_TRUTH["shutter_positions"].items():
        report.check(
            f"canonical trajectory at {sid} = {pos}",
            result.canonical_trajectory is not None
            and result.canonical_trajectory.shutter_position(sid) == pos,
        )
    expected_unique = {"P1": "S1", "P2": "S2", "P7": "S7"}
    for pid, sid in expected_unique.items():
        attr = result.attribution(pid)
        report.check(
            f"{pid} uniquely attributed to {sid} with trajectory",
            attr.unique and attr.possible_shutters == (sid,) and attr.trajectory is not None,
            str(attr.possible_shutters),
        )
    for pid, wanted in {
        "P3": ("S3", "S4"),
        "P4": ("S3", "S4"),
        "P5": ("S5", "S6"),
        "P6": ("S5", "S6"),
    }.items():
        attr = result.attribution(pid)
        report.check(
            f"{pid} honestly ambiguous among {wanted} and has no trajectory",
            not attr.unique and attr.possible_shutters == wanted and attr.trajectory is None,
            str(attr.possible_shutters),
        )
    order = result.order_review
    report.check(
        "order review recovers S1..S7 / P1..P7 chronology with no inversions",
        order is not None
        and tuple(e.shutter_id for e in order.canonical_sequence) == tuple(MASTER_TRUTH["assignment"].values())
        and order.inversions == (),
    )
    recomputed = recompute_lens_trajectory(inp.steps, 5, 100, 0, inp.shutters)
    report.check("canonical truth trajectory is independently recomputable",
                 recomputed == result.canonical_trajectory)

    # Evidence that per-frame width selection would be under-constrained.
    local_widths = set()
    for w in inp.gap_candidates:
        for g0 in range(w + 1):
            t = recompute_lens_trajectory(inp.steps, w, 0, g0, inp.shutters)
            y = t.shutter_position("S1")
            lo = max(inp.start_position_range[0], 100 - y)
            hi = min(inp.start_position_range[1], 100 - y)
            if lo <= hi:
                local_widths.add(w)
    report.check(
        "a single anchor alone admits several widths (per-frame calibration unsafe)",
        local_widths != {5},
        f"P1/S1 local widths={sorted(local_widths)} vs joint widths={list(result.feasible_widths)}",
    )


def validate_ambiguous(report: Report) -> None:
    report.section("4. Weak-constraint roll stays fully ambiguous")
    result = review(build_ambiguous_roll())
    report.check("ambiguous roll feasible", result.feasible)
    report.check(
        "both photos may come from either shutter",
        result.attribution("Q1").possible_shutters == ("A", "B")
        and result.attribution("Q2").possible_shutters == ("A", "B"),
    )
    report.check(
        "ambiguous attributions carry no trajectory",
        all(not a.unique and a.trajectory is None for a in result.attributions),
    )
    report.check(
        "enumeration counts 16 shapes / 336 concrete start interpretations",
        result.solution_shape_count == 16 and result.interpretation_count == 336,
        f"shapes={result.solution_shape_count} interp={result.interpretation_count}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-example", type=str, default=None,
                        help="write the master roll input JSON to this path")
    args = parser.parse_args(argv)

    report = Report()
    validate_backlash(report)
    validate_double_short(report)
    validate_master(report)
    validate_ambiguous(report)

    if args.write_example:
        out = os.path.abspath(args.write_example)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(build_master_roll().to_dict(), fh, indent=2, ensure_ascii=False)
        print(f"\nwrote example input: {out}")

    print(f"\nSUMMARY: {report.passed} passed, {report.failed} failed")
    return 0 if report.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
