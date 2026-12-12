"""cue_replay -- streaming subtitle replay parser and read-end handoff.

Public entry points:

* :class:`StreamingCueParser` / :func:`parse_wire` -- incremental parser that
  emits each cue at its sealing blank line;
* :func:`load_fixture` -- regenerate the P13 reference wire and oracle events;
* :class:`HandoffManager` / :class:`ReadEnd` -- switch read ends at arbitrary
  byte offsets with deterministic release of the old connection and input;
* :class:`ReplayServer` -- loopback TCP replay used by the verification entry.
"""

from .model import Cue, ParseStats
from .parser import (
    RESUME_BYTE_BUDGET,
    StreamingCueParser,
    is_cue_header,
    is_timing_line,
    parse_wire,
    seal_offsets,
)
from .replay import (
    ReplayResult,
    ResumeReport,
    load_fixture,
    load_p13_module,
    mid_note_handoff_offsets,
    pause_at_each_seal,
    random_chunks,
    fixed_chunks,
    byte_chunks,
    resume_report,
    run_replay,
    seal_prefix_chunks,
)
from .handoff import HandoffManager, ReadEnd, mid_note_handoff_scenario
from .server import ReplayServer, connect_start, read_exact, read_until_eof

__all__ = [
    "Cue",
    "ParseStats",
    "RESUME_BYTE_BUDGET",
    "StreamingCueParser",
    "is_cue_header",
    "is_timing_line",
    "parse_wire",
    "seal_offsets",
    "ReplayResult",
    "ResumeReport",
    "load_fixture",
    "load_p13_module",
    "mid_note_handoff_offsets",
    "pause_at_each_seal",
    "random_chunks",
    "fixed_chunks",
    "byte_chunks",
    "resume_report",
    "run_replay",
    "seal_prefix_chunks",
    "HandoffManager",
    "ReadEnd",
    "mid_note_handoff_scenario",
    "ReplayServer",
    "connect_start",
    "read_exact",
    "read_until_eof",
]

__version__ = "1.0.0"
