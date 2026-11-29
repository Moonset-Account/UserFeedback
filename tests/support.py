"""Shared helpers for the test-suite (stdlib only)."""

from __future__ import annotations

import sys
from fractions import Fraction as F
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from label_projection import AlignmentRule, Sample  # noqa: E402


def brute_force_frames(start_s, end_s, alignment: AlignmentRule, upper: int):
    """Independent reference implementation used to cross-check frame assignment."""

    frame = F(1, alignment.frame_rate_hz)
    origin = alignment.grid_origin_s
    out = []
    for k in range(0, upper):
        frame_start = origin + k * frame
        frame_end = frame_start + frame
        if alignment.edge_policy == "overlap":
            hit = min(frame_end, end_s) - max(frame_start, start_s) > 0
        else:
            centre = frame_start + frame / 2
            hit = start_s <= centre < end_s
        if hit:
            out.append(k)
    return out


def make_sample(rate: int, seconds, name: str = "") -> Sample:
    """Build a sample whose duration is exactly ``seconds`` seconds."""

    duration = F(seconds)
    count = duration * rate
    if count.denominator != 1:
        raise AssertionError("test sample duration is not a whole number of frames")
    return Sample(rate, int(count), name)
