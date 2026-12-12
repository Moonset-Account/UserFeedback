"""Convenience facade for the subtitle replay implementation.

The authoritative package is :mod:`cue_replay`; this module re-exports its
public API so the implementation is importable as ``solution`` as well.
"""

from cue_replay import (  # noqa: F401
    Cue,
    HandoffManager,
    ParseStats,
    RESUME_BYTE_BUDGET,
    ReadEnd,
    ReplayResult,
    ReplayServer,
    ResumeReport,
    StreamingCueParser,
    byte_chunks,
    connect_start,
    fixed_chunks,
    is_cue_header,
    is_timing_line,
    load_fixture,
    mid_note_handoff_scenario,
    mid_note_handoff_offsets,
    parse_wire,
    pause_at_each_seal,
    random_chunks,
    read_exact,
    read_until_eof,
    resume_report,
    run_replay,
    seal_offsets,
    seal_prefix_chunks,
)
from cue_replay.cli import main

__all__ = [
    "Cue", "HandoffManager", "ParseStats", "RESUME_BYTE_BUDGET", "ReadEnd",
    "ReplayResult", "ReplayServer", "ResumeReport", "StreamingCueParser",
    "byte_chunks", "connect_start", "fixed_chunks", "is_cue_header",
    "is_timing_line", "load_fixture", "mid_note_handoff_scenario",
    "mid_note_handoff_offsets", "parse_wire", "pause_at_each_seal",
    "random_chunks", "read_exact", "read_until_eof", "resume_report",
    "run_replay", "seal_offsets", "seal_prefix_chunks", "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
