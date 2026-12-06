"""Immutable data model for the authenticated recording timeline.

Coordinate system
-----------------
Every position is an absolute, zero-based sample index on a session's
timeline.  A span is half-open: ``[start, end)`` contains samples
``start, start+1, ..., end-1``.  Each session is its own coordinate
system; two sessions may legitimately use the same indices.

Packet identity
---------------
A packet is identified by ``(session, seq, start, count)``.  ``payload``
is authentication material carried by the transport, not exported audio.
An exact retransmission (identical identity and payload) is a duplicate
and counts once.  Reusing a ``seq`` with a different ``(start, count)``
raises a *dispute*: every claim is preserved and the contested samples
are blocked from export.

Control records
---------------
A pause interval or an end position becomes effective only once it
carries a valid authentication/signature for that session.  Records that
fail authentication are kept as rejected records (with a reason) and
never influence the timeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Role(str, Enum):
    """Authority that signed a control record."""

    RECORDER = "recorder"
    HOTLINE = "hotline"
    GUARDIAN = "guardian"


class RecordState(str, Enum):
    """Lifecycle state of a control record after ingestion."""

    ACTIVE = "active"
    REJECTED = "rejected"


class MarkerIssue(str, Enum):
    """The four labels the receiver must distinguish on a timeline.

    ``COVERED`` and ``PAUSE`` are legitimate.  ``NO_PACKET`` marks
    transport loss inside the session timeline.  ``CONTRADICTION`` marks
    samples whose truth-value is contested (same sequence number claimed
    with different coverage).
    """

    COVERED = "covered"
    PAUSE = "pause"
    NO_PACKET = "no_packet"
    CONTRADICTION = "contradiction"


class ExportFailureKind(str, Enum):
    """Why an export request was refused outright."""

    BEYOND_RECORDED_TIMELINE = "beyond_recorded_timeline"


class SampleConflict(Exception):
    """A sample is claimed by two mutually exclusive intervals."""


class UnknownSession(KeyError):
    """Report or export requested for a session never fed to the ledger."""


class ExportRefused(Exception):
    """An export window fell outside the recorded timeline."""

    def __init__(self, kind: ExportFailureKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _plain_int(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a plain int, got {value!r}")
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


def _nonempty_str(name: str, value) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a str, got {value!r}")
    if not value:
        raise ValueError(f"{name} must be non-empty")
    return value


def _range(name: str, start: int, end: int) -> Tuple[int, int]:
    start = _plain_int(f"{name}.start", start)
    end = _plain_int(f"{name}.end", end)
    if end < start:
        raise ValueError(f"{name} must satisfy end >= start, got [{start}, {end})")
    return start, end


def span_repr(span: Tuple[int, int]) -> str:
    return f"[{span[0]}, {span[1]})"


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Packet:
    """One recording-data packet as delivered by the transport."""

    session: str
    seq: int
    start: int
    count: int
    payload: str = ""
    authenticated: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "session", _nonempty_str("session", self.session))
        object.__setattr__(self, "seq", _plain_int("seq", self.seq))
        object.__setattr__(self, "start", _plain_int("start", self.start))
        object.__setattr__(self, "count", _plain_int("count", self.count))
        if not isinstance(self.payload, str):
            raise ValueError("payload must be a str")
        if not isinstance(self.authenticated, bool):
            raise ValueError("authenticated must be a bool")

    @property
    def end(self) -> int:
        return self.start + self.count

    @property
    def span(self) -> Tuple[int, int]:
        return (self.start, self.end)

    @property
    def packet_id(self) -> str:
        """Stable identity used for dedupe and audit links."""

        return f"{self.session}|seq={self.seq}|start={self.start}|count={self.count}"


@dataclass(frozen=True)
class SignedControlRecord:
    """A signed pause declaration or session-end declaration.

    ``kind`` is ``"pause"`` or ``"end"``.  Records are immutable; the
    ledger stores a ``state=REJECTED`` copy (with a ``rejection`` reason)
    when the record fails authentication, so the rejection survives for
    audit while never affecting coverage or export.  ``role`` is retained
    only as provenance.
    """

    record_id: str
    session: str
    kind: str
    role: Role
    pause_start: Optional[int] = None
    pause_end: Optional[int] = None
    end_position: Optional[int] = None
    reason: str = ""
    authenticated: bool = True
    state: RecordState = RecordState.ACTIVE
    rejection: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "record_id", _nonempty_str("record_id", self.record_id))
        object.__setattr__(self, "session", _nonempty_str("session", self.session))
        if self.kind not in ("pause", "end"):
            raise ValueError(f"kind must be 'pause' or 'end', got {self.kind!r}")
        if not isinstance(self.role, Role):
            raise ValueError(f"role must be a Role, got {self.role!r}")
        if self.kind == "pause":
            start, end = _range("pause", self.pause_start, self.pause_end)
            object.__setattr__(self, "pause_start", start)
            object.__setattr__(self, "pause_end", end)
            object.__setattr__(self, "end_position", None)
        else:
            object.__setattr__(
                self, "end_position", _plain_int("end_position", self.end_position)
            )
            object.__setattr__(self, "pause_start", None)
            object.__setattr__(self, "pause_end", None)
        if not isinstance(self.reason, str):
            raise ValueError("reason must be a str")
        if not isinstance(self.authenticated, bool):
            raise ValueError("authenticated must be a bool")
        if not isinstance(self.state, RecordState):
            raise ValueError("state must be a RecordState")
        if self.rejection is not None and not isinstance(self.rejection, str):
            raise ValueError("rejection must be None or str")

    @property
    def is_active(self) -> bool:
        return self.state is RecordState.ACTIVE

    @property
    def pause_span(self) -> Optional[Tuple[int, int]]:
        if self.kind != "pause":
            return None
        return (self.pause_start, self.pause_end)

    def rejected_copy(self, reason: str) -> "SignedControlRecord":
        from dataclasses import replace

        return replace(self, state=RecordState.REJECTED, rejection=reason)


# ---------------------------------------------------------------------------
# Ingestion results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PacketIngest:
    """Outcome of receiving one packet.

    ``accepted`` means the claim was retained (even if disputed).
    ``duplicate`` means an exact retransmission of a retained claim.
    ``disputed`` means ``(session, seq)`` already had a different span,
    so the claim is retained but blocks coverage.
    ``rejected`` means the packet failed authentication.
    """

    packet: Packet
    accepted: bool
    duplicate: bool = False
    duplicate_of: Optional[str] = None
    disputed: bool = False
    rejection: Optional[str] = None

    @property
    def state(self) -> str:
        if not self.accepted:
            return "rejected"
        if self.duplicate:
            return "duplicate"
        if self.disputed:
            return "disputed"
        return "accepted"


@dataclass(frozen=True)
class ControlIngest:
    """Outcome of receiving one signed control record."""

    record: SignedControlRecord
    duplicate: bool = False
    duplicate_of: Optional[str] = None

    @property
    def accepted(self) -> bool:
        return self.record.is_active

    @property
    def state(self) -> str:
        if not self.record.is_active:
            return "rejected"
        return "duplicate" if self.duplicate else "active"


# ---------------------------------------------------------------------------
# Provenance / report records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PacketRecord:
    """A unique retained packet claim, with its disposition."""

    packet_id: str
    seq: int
    span: Tuple[int, int]
    disputed: bool = False
    beyond_end: bool = False


@dataclass(frozen=True)
class DuplicateRecord:
    """An exact retransmission that was counted only once."""

    packet_id: str
    duplicate_of: str


@dataclass(frozen=True)
class RejectedPacket:
    packet_id: str
    reason: str


@dataclass(frozen=True)
class DisputedPacket:
    """Same ``(session, seq)`` claimed with differing coverage.

    All claims are preserved in arrival order; ``blocked_spans`` is the
    conservative union that cannot be exported.
    """

    seq: int
    spans: Tuple[Tuple[int, int], ...]
    packet_ids: Tuple[str, ...]

    @property
    def blocked_spans(self) -> List[Tuple[int, int]]:
        return merge_spans(self.spans)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "claims": [
                {"packet_id": pid, "start": s, "end": e}
                for pid, (s, e) in zip(self.packet_ids, self.spans)
            ],
            "blocked_spans": [
                {"start": s, "end": e} for s, e in self.blocked_spans
            ],
        }


@dataclass(frozen=True)
class ControlConflict:
    """Signed records that disagree with each other or with packets."""

    kind: str
    detail: str
    record_ids: Tuple[str, ...] = ()
    packet_ids: Tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "record_ids": list(self.record_ids),
            "packet_ids": list(self.packet_ids),
        }


@dataclass(frozen=True)
class MarkerSegment:
    """A maximal same-label half-open stretch of a session timeline.

    Segments never overlap and adjacent segments only share boundaries.
    ``packets`` / ``record_ids`` / ``disputed_packet_ids`` are the source
    records this label depends on.
    """

    session: str
    start: int
    end: int
    issue: MarkerIssue
    packets: Tuple[str, ...] = ()
    disputed_packet_ids: Tuple[str, ...] = ()
    record_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("segment end must be >= start")
        if not isinstance(self.issue, MarkerIssue):
            raise ValueError("issue must be a MarkerIssue")

    @property
    def span(self) -> Tuple[int, int]:
        return (self.start, self.end)

    def to_dict(self) -> dict:
        return {
            "session": self.session,
            "start": self.start,
            "end": self.end,
            "issue": self.issue.value,
            "packets": list(self.packets),
            "disputed_packet_ids": list(self.disputed_packet_ids),
            "record_ids": list(self.record_ids),
        }


@dataclass(frozen=True)
class PauseLeak:
    """Audio that arrived inside an authorized pause; never exportable.

    ``packet_span`` and ``pause_span`` are the full source spans;
    ``overlap_span`` is their exact intersection (clipped to the recorded
    timeline) - the forbidden audio.
    """

    packet_id: str
    packet_span: Tuple[int, int]
    pause_span: Tuple[int, int]
    overlap_span: Tuple[int, int]
    record_ids: Tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "packet_id": self.packet_id,
            "packet_span": {"start": self.packet_span[0], "end": self.packet_span[1]},
            "pause_span": {"start": self.pause_span[0], "end": self.pause_span[1]},
            "overlap_span": {
                "start": self.overlap_span[0],
                "end": self.overlap_span[1],
            },
            "record_ids": list(self.record_ids),
        }


@dataclass(frozen=True)
class TimelineReport:
    """The assembled, labelled timeline of one session."""

    session: str
    domain: Tuple[int, int]
    end_signed: bool
    end_position: Optional[int]
    end_record_ids: Tuple[str, ...]
    segments: Tuple[MarkerSegment, ...]
    packets: Tuple[PacketRecord, ...]
    duplicates: Tuple[DuplicateRecord, ...]
    rejected_packets: Tuple[RejectedPacket, ...]
    rejected_records: Tuple[SignedControlRecord, ...]
    disputed: Tuple[DisputedPacket, ...]
    control_conflicts: Tuple[ControlConflict, ...]
    pause_records: Tuple[SignedControlRecord, ...]
    pause_leaks: Tuple[PauseLeak, ...]

    def segments_of(self, issue: MarkerIssue) -> Tuple[MarkerSegment, ...]:
        return tuple(seg for seg in self.segments if seg.issue is issue)

    def to_dict(self) -> dict:
        return {
            "session": self.session,
            "domain": {"start": self.domain[0], "end": self.domain[1]},
            "end_signed": self.end_signed,
            "end_position": self.end_position,
            "end_record_ids": list(self.end_record_ids),
            "segments": [seg.to_dict() for seg in self.segments],
            "packets": [
                {
                    "packet_id": p.packet_id,
                    "seq": p.seq,
                    "start": p.span[0],
                    "end": p.span[1],
                    "disputed": p.disputed,
                    "beyond_end": p.beyond_end,
                }
                for p in self.packets
            ],
            "duplicates": [
                {"packet_id": d.packet_id, "duplicate_of": d.duplicate_of}
                for d in self.duplicates
            ],
            "rejected_packets": [
                {"packet_id": r.packet_id, "reason": r.reason}
                for r in self.rejected_packets
            ],
            "rejected_records": [
                {
                    "record_id": r.record_id,
                    "kind": r.kind,
                    "reason": r.rejection,
                }
                for r in self.rejected_records
            ],
            "disputed": [d.to_dict() for d in self.disputed],
            "control_conflicts": [c.to_dict() for c in self.control_conflicts],
            "pause_records": [
                {
                    "record_id": r.record_id,
                    "start": r.pause_start,
                    "end": r.pause_end,
                    "role": r.role.value,
                    "reason": r.reason,
                }
                for r in self.pause_records
            ],
            "pause_leaks": [leak.to_dict() for leak in self.pause_leaks],
        }


# ---------------------------------------------------------------------------
# Export records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PacketEvidence:
    """A packet contributing to an exported segment.

    ``span`` is the exported portion (packet span clipped to the approved
    window); ``source_span`` is the packet's full claimed span.  ``span``
    is always outside any authorized pause or contradiction.
    """

    packet_id: str
    source_span: Tuple[int, int]
    span: Tuple[int, int]

    @property
    def clipped(self) -> bool:
        return self.span != self.source_span

    def to_dict(self) -> dict:
        return {
            "packet_id": self.packet_id,
            "source_start": self.source_span[0],
            "source_end": self.source_span[1],
            "start": self.span[0],
            "end": self.span[1],
            "clipped": self.clipped,
        }


@dataclass(frozen=True)
class ExportSegment:
    """One manifest entry inside an approved export window."""

    session: str
    start: int
    end: int
    issue: MarkerIssue
    evidence: Tuple[PacketEvidence, ...] = ()
    disputed_packet_ids: Tuple[str, ...] = ()
    record_ids: Tuple[str, ...] = ()

    @property
    def span(self) -> Tuple[int, int]:
        return (self.start, self.end)

    @property
    def exportable(self) -> bool:
        return self.issue is MarkerIssue.COVERED

    def to_dict(self) -> dict:
        return {
            "session": self.session,
            "start": self.start,
            "end": self.end,
            "issue": self.issue.value,
            "exportable": self.exportable,
            "packets": [ev.to_dict() for ev in self.evidence],
            "disputed_packet_ids": list(self.disputed_packet_ids),
            "record_ids": list(self.record_ids),
        }


@dataclass(frozen=True)
class ExportManifest:
    """The auditable manifest for one half-open export window."""

    session: str
    window: Tuple[int, int]
    domain: Tuple[int, int]
    segments: Tuple[ExportSegment, ...]

    @property
    def exportable_spans(self) -> List[Tuple[int, int]]:
        return [s.span for s in self.segments if s.exportable]

    @property
    def prohibited_spans(self) -> List[Tuple[int, int]]:
        return [
            s.span
            for s in self.segments
            if s.issue in (MarkerIssue.PAUSE, MarkerIssue.CONTRADICTION)
        ]

    @property
    def missing_spans(self) -> List[Tuple[int, int]]:
        return [s.span for s in self.segments if s.issue is MarkerIssue.NO_PACKET]

    def to_dict(self) -> dict:
        return {
            "session": self.session,
            "window": {"start": self.window[0], "end": self.window[1]},
            "domain": {"start": self.domain[0], "end": self.domain[1]},
            "segments": [seg.to_dict() for seg in self.segments],
        }


# ---------------------------------------------------------------------------
# Span algebra (integer arithmetic on half-open intervals)
# ---------------------------------------------------------------------------


def merge_spans(spans: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Merge half-open spans into a minimal sorted, disjoint list."""

    ordered = sorted((s, e) for s, e in spans if e > s)
    merged: List[Tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def intersect_spans(left, right) -> List[Tuple[int, int]]:
    """Intersection of two span collections."""

    left = merge_spans(left)
    right = merge_spans(right)
    out: List[Tuple[int, int]] = []
    i = j = 0
    while i < len(left) and j < len(right):
        a_start, a_end = left[i]
        b_start, b_end = right[j]
        start = max(a_start, b_start)
        end = min(a_end, b_end)
        if end > start:
            out.append((start, end))
        if a_end < b_end:
            i += 1
        else:
            j += 1
    return out


def subtract_spans(spans, remove) -> List[Tuple[int, int]]:
    """``spans`` minus ``remove``."""

    kept = merge_spans(spans)
    for r_start, r_end in merge_spans(remove):
        next_kept: List[Tuple[int, int]] = []
        for start, end in kept:
            if r_end <= start or r_start >= end:
                next_kept.append((start, end))
                continue
            if start < r_start:
                next_kept.append((start, r_start))
            if end > r_end:
                next_kept.append((r_end, end))
        kept = next_kept
    return kept


def clip_spans(spans, window: Tuple[int, int]) -> List[Tuple[int, int]]:
    """Intersect a span collection with one half-open window."""

    return intersect_spans(spans, [window])


def overlap(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    return max(a[0], b[0]) < min(a[1], b[1])


def assert_disjoint(spans: Sequence[Tuple[int, int]], what: str = "intervals") -> None:
    """Raise ``SampleConflict`` if two spans share a sample."""

    ordered = sorted(spans)
    for (a_start, a_end), (b_start, b_end) in zip(ordered, ordered[1:]):
        if b_start < a_end:
            raise SampleConflict(
                f"{what} overlap: sample {b_start} in {span_repr((a_start, a_end))} "
                f"and {span_repr((b_start, b_end))}"
            )
