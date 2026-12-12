"""Data model for the P13 subtitle replay wire format.

The reference generator ``P13.py`` concatenates, for every cue, a remark
(NOTE) block that contains a timeline-looking line and then the real cue
block::

    NOTE draft
    00:01 --> 00:03        # decoy: looks like a timing line, belongs to NOTE
    label
    <blank>
    cue-0                   # cue identifier (first line of the cue block)
    0:01 --> 0:03           # real time range (second line of the cue block)
    one                     # body lines (arrows may appear here too)
    text --> word
    标注
    <blank>                 # seal: the cue becomes readable at this newline

Every ``Cue`` carries absolute byte offsets so the streaming behaviour can be
checked against the offsets recorded by ``P13.Pack.events``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class Cue:
    """One fully sealed subtitle cue.

    Attributes:
        ordinal: zero-based emission order inside the parser that produced it.
        cue_id: exact first line of the cue block (``"cue-0"`` ...).
        timing: exact second line, e.g. ``"108:01 --> 108:03"``.
        body: the block's body lines in original order (may contain ``-->``).
        start_offset: absolute byte offset of the first byte of ``cue_id``.
        seal_offset: absolute byte offset just after the sealing blank line's
            newline.  This is exactly the offset stored in ``P13`` events.
    """

    ordinal: int
    cue_id: str
    timing: str
    body: tuple[str, ...]
    start_offset: int
    seal_offset: int

    def to_event(self) -> list:
        """Return the ``['cue', id, timing, body]`` payload used by P13."""
        return ["cue", self.cue_id, self.timing, list(self.body)]

    def matches_event(self, event: Sequence) -> bool:
        """Compare against a P13 ``events`` entry ``[offset, payload]``."""
        offset, payload = event
        if int(offset) != self.seal_offset:
            return False
        if len(payload) != 4 or payload[0] != "cue":
            return False
        return (
            payload[1] == self.cue_id
            and payload[2] == self.timing
            and list(payload[3]) == list(self.body)
        )


@dataclass
class ParseStats:
    """Counters useful for the observable verification metrics."""

    bytes_consumed: int = 0
    lines_seen: int = 0
    blocks_sealed: int = 0
    cue_blocks: int = 0
    note_blocks: int = 0
    ignored_blocks: int = 0
    timing_like_lines: int = 0
    arrow_lines: int = 0
    peak_retained_bytes: int = 0
    false_cues: int = 0

    def as_dict(self) -> dict:
        return {
            "bytes_consumed": self.bytes_consumed,
            "lines_seen": self.lines_seen,
            "blocks_sealed": self.blocks_sealed,
            "cue_blocks": self.cue_blocks,
            "note_blocks": self.note_blocks,
            "ignored_blocks": self.ignored_blocks,
            "timing_like_lines": self.timing_like_lines,
            "arrow_lines": self.arrow_lines,
            "peak_retained_bytes": self.peak_retained_bytes,
            "false_cues": self.false_cues,
        }
