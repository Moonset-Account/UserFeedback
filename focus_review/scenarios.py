"""Local synthetic forensic rolls used by the tests and validation script.

No external data or network access is involved.  Every expected lens position
below is hand-derived from the persistent-gap integrator documented in
:mod:`focus_review.backlash`.
"""

from __future__ import annotations

from .model import (
    PhotoRecord,
    ReviewInput,
    ShutterRecord,
    StepRecord,
)

__all__ = [
    "build_double_short_roll",
    "DOUBLE_SHORT_TRUTH",
    "build_master_roll",
    "MASTER_TRUTH",
    "build_ambiguous_roll",
]


# ---------------------------------------------------------------------------
# Decisive backlash case:
#   w = 5, x0 = 100, g0 = 0
#   R1: forward  +3  (short reversal; gap phase 0 -> 3, lens does not move)
#   R2: backward  -4  (second short reversal; the first 3 backward pulses
#                       close the partial gap left by R1, the 4th drives the
#                       lens one step to 99)
# A naive "every reversal pays a fresh full w dead stroke" model would keep
# the lens at 100 after R2 (4 < 5) and mis-attribute the calibrated photo.
# ---------------------------------------------------------------------------

DOUBLE_SHORT_TRUTH = {
    "width": 5,
    "start_position": 100,
    "initial_gap": 0,
    "shutter_positions": {"S_A": 100, "S_B": 99},
    "assignment": {"P_A": "S_A", "P_B": "S_B"},
    "pulse_trace": [
        (0, 100, 0),
        (1, 100, 1),
        (2, 100, 2),
        (3, 100, 3),
        (2, 100, 2),
        (1, 100, 1),
        (0, 100, 0),
        (-1, 99, 0),
    ],
}


def build_double_short_roll(*, enumerate_phase: bool = False) -> ReviewInput:
    steps = (
        StepRecord(time=1.0, direction=+1, steps=3, label="R1 F+3"),
        StepRecord(time=2.0, direction=-1, steps=4, label="R2 B-4"),
    )
    shutters = (
        ShutterRecord("S_A", time=1.5),
        ShutterRecord("S_B", time=2.5),
    )
    photos = (
        PhotoRecord(
            "P_A",
            candidate_shutters=("S_A", "S_B"),
            scale_interval=(100, 100),
            note="scale bar pins the first shutter position",
        ),
        PhotoRecord(
            "P_B",
            candidate_shutters=("S_A", "S_B"),
            scale_interval=(99, 99),
            note="scale bar pins the position after the second short reversal",
        ),
    )
    return ReviewInput(
        steps=steps,
        shutters=shutters,
        photos=photos,
        gap_candidates=(5,) if not enumerate_phase else (3, 4, 5),
        start_position_range=(95, 105),
        initial_gap=None if enumerate_phase else 0,
    )


# ---------------------------------------------------------------------------
# Rich interleaved roll.  Ground truth: w = 5, x0 = 100, g0 = 0.
#
#   t=1.0 R1 F+3   g 0->3, x=100                 (short reversal #1)
#   t=1.5 S1                         x=100 g=3
#   t=2.0 R2 B-4   g 3->0 then one drive: x=99   (short reversal #2, partial
#                                                 gap reused)
#   t=2.5 S2                         x=99  g=0
#   t=3.0 R3 F+6   5 take-up + 1 drive: x=100 g=5
#   t=3.5 S3                         x=100 g=5
#   t=4.0 R4 B-3   g 5->2, x stays 100            (short reversal)
#   t=4.5 S4                         x=100 g=2
#   t=5.0 R5 B-6   2 take-up (g2->0) + 4 drive: x=96
#   t=5.5 S5                         x=96 g=0
#   t=6.0 R6 F+2   g 0->2, x stays 96            (short reversal)
#   t=6.5 S6                         x=96 g=2
#   t=7.0 R7 F+5   3 take-up (g2->5) + 2 drive: x=98
#   t=7.5 S7                         x=98 g=5
# ---------------------------------------------------------------------------

MASTER_TRUTH = {
    "width": 5,
    "start_position": 100,
    "initial_gap": 0,
    "shutter_positions": {
        "S1": 100,
        "S2": 99,
        "S3": 100,
        "S4": 100,
        "S5": 96,
        "S6": 96,
        "S7": 98,
    },
    "assignment": {
        "P1": "S1",
        "P2": "S2",
        "P3": "S3",
        "P4": "S4",
        "P5": "S5",
        "P6": "S6",
        "P7": "S7",
    },
    "scale_anchors": {
        "P1": (100, 100),
        "P2": (99, 99),
        "P3": (100, 100),
        "P5": (96, 96),
        "P7": (98, 98),
    },
}


def build_master_roll() -> ReviewInput:
    steps = (
        StepRecord(time=1.0, direction=+1, steps=3, label="R1 F+3"),
        StepRecord(time=2.0, direction=-1, steps=4, label="R2 B-4"),
        StepRecord(time=3.0, direction=+1, steps=6, label="R3 F+6"),
        StepRecord(time=4.0, direction=-1, steps=3, label="R4 B-3"),
        StepRecord(time=5.0, direction=-1, steps=6, label="R5 B-6"),
        StepRecord(time=6.0, direction=+1, steps=2, label="R6 F+2"),
        StepRecord(time=7.0, direction=+1, steps=5, label="R7 F+5"),
    )
    shutters = (
        ShutterRecord("S1", time=1.5),
        ShutterRecord("S2", time=2.5),
        ShutterRecord("S3", time=3.5),
        ShutterRecord("S4", time=4.5),
        ShutterRecord("S5", time=5.5),
        ShutterRecord("S6", time=6.5),
        ShutterRecord("S7", time=7.5),
    )
    # Candidate sets overlap neighbours so matching/global constraints carry
    # part of the disambiguation.  P4/P6 have no scale anchor.
    photos = (
        PhotoRecord("P1", ("S1", "S2"), scale_interval=(100, 100)),
        PhotoRecord("P2", ("S1", "S2", "S3"), scale_interval=(99, 99)),
        PhotoRecord("P3", ("S2", "S3", "S4"), scale_interval=(100, 100)),
        PhotoRecord("P4", ("S3", "S4", "S5")),
        PhotoRecord("P5", ("S4", "S5", "S6"), scale_interval=(96, 96)),
        PhotoRecord("P6", ("S5", "S6", "S7")),
        PhotoRecord("P7", ("S6", "S7"), scale_interval=(98, 98)),
    )
    return ReviewInput(
        steps=steps,
        shutters=shutters,
        photos=photos,
        gap_candidates=(3, 4, 5, 6),
        start_position_range=(90, 110),
        initial_gap=None,
    )


# ---------------------------------------------------------------------------
# Small roll where constraints are deliberately weak: both photos stay
# ambiguous between two shutters across legal interpretations.
# ---------------------------------------------------------------------------

def build_ambiguous_roll() -> ReviewInput:
    steps = (
        StepRecord(time=1.0, direction=+1, steps=10, label="F+10"),
    )
    shutters = (
        ShutterRecord("A", time=0.5),
        ShutterRecord("B", time=1.5),
    )
    photos = (
        PhotoRecord("Q1", ("A", "B"), scale_interval=None),
        PhotoRecord("Q2", ("A", "B"), scale_interval=None),
    )
    return ReviewInput(
        steps=steps,
        shutters=shutters,
        photos=photos,
        gap_candidates=(2, 4),
        start_position_range=(0, 20),
    )
