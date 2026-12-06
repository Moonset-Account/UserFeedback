"""Recording timeline: authenticated audio timeline assembly and export.

Public API
----------
Model types (``recording_timeline.model``): ``Packet``,
``SignedControlRecord``, ``Role``, ``RecordState``, ``MarkerIssue``,
``SampleConflict``, ``ExportFailureKind``, ``ExportRefused``,
``UnknownSession``, plus the report/export records and span helpers.

Ledger (``recording_timeline.store``): ``TimelineLedger``,
``SessionLedger``.
"""

from .model import (
    DisputedPacket,
    DuplicateRecord,
    ExportFailureKind,
    ExportManifest,
    ExportRefused,
    ExportSegment,
    MarkerIssue,
    MarkerSegment,
    Packet,
    PacketEvidence,
    PacketIngest,
    PacketRecord,
    PauseLeak,
    RecordState,
    RejectedPacket,
    Role,
    SampleConflict,
    SignedControlRecord,
    TimelineReport,
    UnknownSession,
    assert_disjoint,
    clip_spans,
    intersect_spans,
    merge_spans,
    overlap,
    span_repr,
    subtract_spans,
)
from .store import SessionLedger, TimelineLedger

__all__ = [
    "DisputedPacket",
    "DuplicateRecord",
    "ExportFailureKind",
    "ExportManifest",
    "ExportRefused",
    "ExportSegment",
    "MarkerIssue",
    "MarkerSegment",
    "Packet",
    "PacketEvidence",
    "PacketIngest",
    "PacketRecord",
    "PauseLeak",
    "RecordState",
    "RejectedPacket",
    "Role",
    "SampleConflict",
    "SignedControlRecord",
    "TimelineReport",
    "UnknownSession",
    "assert_disjoint",
    "clip_spans",
    "intersect_spans",
    "merge_spans",
    "overlap",
    "span_repr",
    "subtract_spans",
    "SessionLedger",
    "TimelineLedger",
]
