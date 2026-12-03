"""adj_sync — controllable-clock adjacency synchronization lab.

A small, deterministic link-state advertisement synchronization module used to
study sequence-number wraparound (seq space 0..7) via per-generation clear
records, summary exchange, digest-bound acknowledgements and conflict
quarantine.

Public API (see README.md for the full guide):

    Lab, ControlledClock, MessageBus
    SyncNode, NodeSnapshot, Edge, PendingItem
    Advertisement, LinkState, LsaRef, ClearRecord, ClearRef, Summary, Watermark
    ConflictRecord, StaleAckRecord, Event
    spf, routes_from_edges
    build_stale_ack_demo, run_stale_ack_demo
"""

from .clock import ControlledClock
from .bus import MessageBus, MessageEnvelope
from .model import (
    SEQ_MIN,
    SEQ_MAX,
    SEQ_SPACE,
    GEN_START,
    LinkState,
    Advertisement,
    LsaRef,
    ClearRecord,
    ClearRef,
    Watermark,
    SummaryEntry,
    Summary,
    SyncRequest,
    LsaMessage,
    ClearMessage,
    AckPayload,
    ConflictRecord,
    Event,
    StreamKey,
    stream_key,
    key_to_str,
    content_digest,
    clear_digest,
    canonical_json,
)
from .node import SyncNode, Adjacency, EntryStatus, PendingRequest
from .lab import Lab, NodeSnapshot, EdgeView, PendingItem
from .routing import spf, RouteTable
from .scenario import build_stale_ack_demo, run_stale_ack_demo, ScenarioReport

__all__ = [
    "ControlledClock",
    "MessageBus",
    "MessageEnvelope",
    "SEQ_MIN",
    "SEQ_MAX",
    "SEQ_SPACE",
    "GEN_START",
    "LinkState",
    "Advertisement",
    "LsaRef",
    "ClearRecord",
    "ClearRef",
    "Watermark",
    "SummaryEntry",
    "Summary",
    "SyncRequest",
    "LsaMessage",
    "ClearMessage",
    "AckPayload",
    "ConflictRecord",
    "Event",
    "StreamKey",
    "stream_key",
    "key_to_str",
    "content_digest",
    "clear_digest",
    "canonical_json",
    "SyncNode",
    "Adjacency",
    "EntryStatus",
    "PendingRequest",
    "Lab",
    "NodeSnapshot",
    "EdgeView",
    "PendingItem",
    "spf",
    "RouteTable",
    "build_stale_ack_demo",
    "run_stale_ack_demo",
    "ScenarioReport",
]

__version__ = "1.0.0"
