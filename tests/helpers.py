"""Helpers for building synthetic observations in tests."""
from __future__ import annotations

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from fractions import Fraction

from serial_rx.model import (
    HIGH,
    LOW,
    MISSING,
    Candidate,
    RxConfig,
    _bit_literals,
)


def sample_cells(candidate: Candidate, edge_cell: int, offsets, bit_k: int):
    """Return the three floor-cell indices the model samples for one bit."""
    cfg = RxConfig(candidates=[candidate], offsets=offsets)
    _lits, recs, ok = _bit_literals(
        [MISSING] * 256, candidate, edge_cell, bit_k, cfg.offsets
    )
    assert ok
    return tuple(r.cell for r in recs)


def build_frame(
    byte: int,
    candidate: Candidate,
    offsets=(-Fraction(1, 2), Fraction(1, 2)),
    edge_cell: int = 1,
    lead: int = 1,
    tail: int = 2,
) -> list[int]:
    """Build a concrete, legal observation containing one frame for *byte*.

    Levels are assigned per sampled cell so that the model's majority decision
    reproduces the exact frame bits. Cells not touched by a sample default to
    the surrounding line level (LOW inside the frame, HIGH outside).
    """
    bits = [LOW] * 10
    for k in range(7):
        bits[k + 1] = (byte >> k) & 1
    bits[8] = sum(bits[1:8]) % 2  # even parity
    bits[9] = HIGH

    frame_span = int(10 * candidate.width + 10 * candidate.drift)
    total = lead + frame_span + tail
    cells = [HIGH] * lead + [LOW] * (total - lead)
    for k in range(10):
        a, b, c = sample_cells(candidate, edge_cell, offsets, k)
        for idx in (a, b, c):
            cells[idx] = bits[k]
    return cells


def default_config(width=4, reset_bound=100, drift=0, offsets=None):
    cfg_kw = {}
    if offsets is not None:
        cfg_kw["offsets"] = offsets
    return RxConfig(
        candidates=[Candidate(width, drift)],
        reset_bound=reset_bound,
        **cfg_kw,
    )
