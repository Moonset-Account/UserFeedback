"""Replay drivers and measurement helpers.

These turn the P13 reference generator into deterministic streaming scenarios:

* ``load_fixture`` runs the published ``P13.py`` generator in-process and
  returns the wire bytes plus the oracle ``events`` (the same data the CLI
  prints as JSON).
* chunk plans reproduce byte-at-a-time / fixed-size / random-cut replays and
  explicit pauses exactly at blank-line seals.
* ``resume_report`` proves the "192 bytes from any byte" continuation property
  exhaustively over every offset of a real 109-cue wire.
"""

from __future__ import annotations

import importlib.util
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional, Sequence

from .model import Cue
from .parser import RESUME_BYTE_BUDGET, StreamingCueParser, seal_offsets

PROJECT_ROOT = Path(__file__).resolve().parent.parent
P13_PATH = PROJECT_ROOT / "P13.py"


def load_p13_module():
    """Load the preserved public reference material ``P13.py``."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    spec = importlib.util.spec_from_file_location("p13_reference", P13_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise RuntimeError(f"cannot load {P13_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_fixture(records: int = 109, seed: int = 17):
    """Generate a fixture with the published P13 generator.

    Returns ``(wire: bytes, events: list[[offset, payload]])`` where each
    event payload is ``['cue', cue_id, timing, body_lines]``.
    """
    p13 = load_p13_module()
    pack = p13.subtitle_rows(random.Random(seed), records)
    wire = bytes(pack.data)
    events = [list(ev) for ev in pack.events]
    return wire, events


# ---------------------------------------------------------------- chunk plans
def byte_chunks(wire: bytes) -> Iterator[bytes]:
    for i in range(len(wire)):
        yield wire[i : i + 1]


def fixed_chunks(wire: bytes, size: int) -> Iterator[bytes]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    for i in range(0, len(wire), size):
        yield wire[i : i + size]


def random_chunks(wire: bytes, rng: random.Random, max_size: int = 37) -> Iterator[bytes]:
    pos = 0
    n = len(wire)
    while pos < n:
        size = rng.randint(1, max_size)
        yield wire[pos : pos + size]
        pos += size


def seal_prefix_chunks(wire: bytes, seals: Sequence[int]) -> Iterator[bytes]:
    """Feed the wire as successive prefixes ending at each seal offset.

    The first chunk is ``wire[:seals[0]]``; later chunks are the bytes between
    consecutive seal boundaries.  Every chunk therefore ends exactly on a
    blank-line seal.
    """
    prev = 0
    for s in seals:
        yield wire[prev:s]
        prev = s
    if prev < len(wire):
        yield wire[prev:]


@dataclass
class ReplayResult:
    cues: list[Cue]
    #: For each cue, the parser position immediately after the feed call that
    #: produced it (byte-wise replays make this exactly the seal offset).
    emission_positions: list[int] = field(default_factory=list)
    feed_calls: int = 0
    max_retained_bytes: int = 0
    stats: dict = field(default_factory=dict)


def run_replay(
    wire: bytes,
    chunks: Iterable[bytes],
    parser: Optional[StreamingCueParser] = None,
    record_emission_positions: bool = False,
) -> ReplayResult:
    """Drive a parser over an arbitrary chunk iterator."""
    parser = parser or StreamingCueParser()
    emission_positions: list[int] = []
    feed_calls = 0
    for chunk in chunks:
        produced = parser.feed(chunk)
        feed_calls += 1
        if record_emission_positions:
            for _ in produced:
                emission_positions.append(parser.position)
    parser.finish()
    return ReplayResult(
        cues=list(parser.cues),
        emission_positions=emission_positions,
        feed_calls=feed_calls,
        max_retained_bytes=parser.stats.peak_retained_bytes,
        stats=parser.stats.as_dict(),
    )


# ------------------------------------------------------------- pause semantics
def pause_at_each_seal(wire: bytes, cue_seals: Sequence[int]) -> list[dict]:
    """Replay prefixes that stop exactly at every cue seal (the blank pause).

    At each pause the parser receives *only* the bytes up to that seal and no
    following byte.  The cue belonging to that seal must already be present.
    Returns one observation per cue seal.
    """
    parser = StreamingCueParser()
    observations: list[dict] = []
    prev = 0
    for idx, seal in enumerate(cue_seals):
        parser.feed(wire[prev:seal])
        prev = seal
        observations.append(
            {
                "seal_offset": seal,
                "cues_after_pause": len(parser.cues),
                "last_cue_id": parser.cues[-1].cue_id if parser.cues else None,
                "last_cue_seal": parser.cues[-1].seal_offset if parser.cues else None,
                "emitted_at_seal": bool(
                    parser.cues and parser.cues[-1].seal_offset == seal
                ),
            }
        )
    return observations


# ------------------------------------------------------- arbitrary-byte resume
@dataclass
class ResumeReport:
    offsets_tested: int
    max_resync_distance: int
    max_resync_offset: int
    budget: int
    max_retained_bytes: int
    phantom_count: int
    mismatched: list[str]
    suffix_ok: int
    all_offsets_within_budget: bool

    def as_dict(self) -> dict:
        return {
            "offsets_tested": self.offsets_tested,
            "max_resync_distance": self.max_resync_distance,
            "max_resync_offset": self.max_resync_offset,
            "budget": self.budget,
            "max_retained_bytes": self.max_retained_bytes,
            "phantom_count": self.phantom_count,
            "mismatched": self.mismatched,
            "suffix_ok": self.suffix_ok,
            "all_offsets_within_budget": self.all_offsets_within_budget,
        }


def resume_report(
    wire: bytes,
    events: Sequence[Sequence],
    budget: int = RESUME_BYTE_BUDGET,
    offsets: Optional[range] = None,
) -> ResumeReport:
    """Attach a fresh reader at *every* byte offset and continue to EOF.

    Guarantees checked per offset ``k``:

    * the parser re-synchronises at a block seal within ``budget`` bytes;
    * every emitted cue is a genuine oracle cue (no phantom hints);
    * emitted cues are exactly the oracle cues whose block starts at or after
      ``k`` (a reader joining inside an already-open block cannot recover that
      block's header, but never invents a replacement).
    """
    oracle = {payload[1]: (int(off), payload) for off, payload in events}
    cue_start_by_id = {payload[1]: _cue_start_for(wire, payload[1]) for _, payload in events}
    seals = seal_offsets(wire)

    if offsets is None:
        offsets = range(len(wire))

    max_dist = 0
    max_at = -1
    max_retained = 0
    phantom = 0
    mismatched: list[str] = []
    suffix_ok = 0
    within = True

    for k in offsets:
        # Bytes from the handoff point to the next block seal (re-sync point).
        later = [s - k for s in seals if s >= k]
        dist = min(later) if later else len(wire) - k
        if dist > max_dist:
            max_dist = dist
            max_at = k
        if dist > budget:
            within = False

        parser = StreamingCueParser(start_offset=k)
        cues = parser.parse(wire[k:])
        if parser.stats.peak_retained_bytes > max_retained:
            max_retained = parser.stats.peak_retained_bytes

        # Every emitted cue must be a real oracle cue with exact identity.
        for cue in cues:
            if cue.cue_id not in oracle:
                phantom += 1
                mismatched.append(f"k={k}: phantom id {cue.cue_id!r}")
                continue
            off, payload = oracle[cue.cue_id]
            if cue.seal_offset != off or not cue.matches_event([off, payload]):
                mismatched.append(f"k={k}: mismatch for {cue.cue_id}")
            # A resumed reader may only report a block whose header lies at or
            # after the handoff offset.
            if cue.start_offset < k:
                mismatched.append(
                    f"k={k}: {cue.cue_id} start {cue.start_offset} precedes handoff"
                )

        # The expected suffix: oracle cues whose block start is >= k.
        expected_ids = [
            payload[1]
            for _, payload in events
            if cue_start_by_id[payload[1]] >= k
        ]
        got_ids = [c.cue_id for c in cues]
        if got_ids == expected_ids:
            suffix_ok += 1
        else:
            mismatched.append(
                f"k={k}: suffix mismatch expected {expected_ids[:3]}... "
                f"got {got_ids[:3]}..."
            )

    return ResumeReport(
        offsets_tested=len(list(offsets)),
        max_resync_distance=max_dist,
        max_resync_offset=max_at,
        budget=budget,
        max_retained_bytes=max_retained,
        phantom_count=phantom,
        mismatched=mismatched,
        suffix_ok=suffix_ok,
        all_offsets_within_budget=within,
    )


def _cue_start_for(wire: bytes, cue_id: str) -> int:
    marker = cue_id.encode("utf-8") + b"\n"
    return wire.find(marker)


def mid_note_handoff_offsets(wire: bytes, events: Sequence[Sequence], cue_index: int = 3):
    """Pick a handoff byte strictly inside the NOTE block preceding cue i.

    Returns ``(note_start, decoy_line_start, handoff_k, cue_start)``.
    """
    cue_id = events[cue_index][1][1]
    cue_start = _cue_start_for(wire, cue_id)
    # The NOTE block is the 34-byte constant prefix immediately before cue start
    # in the P13 generator; derive it from the known decoy marker instead.
    decoy = b"NOTE draft\n00:01 --> 00:03\nlabel\n\n"
    note_start = wire.rfind(decoy, 0, cue_start + len(decoy))
    if note_start < 0:
        raise RuntimeError("could not locate NOTE block")
    decoy_line_start = note_start + len(b"NOTE draft\n")
    # Two bytes into the timeline-looking line, so the new reader starts
    # mid-line (the hardest resumption case inside the remark).
    k = decoy_line_start + 2
    return note_start, decoy_line_start, k, cue_start
