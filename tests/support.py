"""Shared helpers for the receiver tests (synthetic data builders)."""
from __future__ import annotations

import sys
from pathlib import Path

# Make the library importable regardless of the discovery directory.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from line_adapter import FrameFormat, LineEncoder, LineReceiver  # noqa: F401

# Sample format: 7 normal slots + PJO + NJO, container length 4.
# Normal frame payload = 8 bytes = 2 containers; frame = 10 wire bytes.
FMT = FrameFormat(normal_slots=7, container_len=4)


def source_bytes(n: int) -> bytes:
    """Deterministic, easily recognisable container-stream bytes."""
    return bytes((i * 37 + 11) % 256 for i in range(n))


def placed_stream(log) -> list:
    """Flatten an encoder log into [( (frame, slot), byte ), ...]."""
    out = []
    for rec in log:
        for slot, byte in rec["payload"]:
            out.append(((rec["frame"], slot), byte))
    return out


def group_containers(placed, start: int, container_len: int) -> list:
    """Group placed[start:] into complete containers."""
    out = []
    i = start
    while i + container_len <= len(placed):
        out.append(placed[i : i + container_len])
        i += container_len
    return out


def assert_containers_match(testcase, containers, expected_groups) -> None:
    """Assert data and per-byte positions of emitted containers."""
    testcase.assertEqual(
        len(containers),
        len(expected_groups),
        msg=f"container count {len(containers)} != {len(expected_groups)}",
    )
    for got, group in zip(containers, expected_groups):
        testcase.assertEqual(got.data, bytes(byte for _, byte in group))
        testcase.assertEqual(
            tuple((p.frame, p.slot) for p in got.positions),
            tuple(pos for pos, _ in group),
        )


def gap_positions(gap) -> tuple:
    return tuple((p.frame, p.slot) for p in gap.positions)
