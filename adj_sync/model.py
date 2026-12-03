"""Domain model: identifiers, wire records and digest helpers.

The sequence space is deliberately tiny (0..7, eight values) so that
wraparound / generation roll-over can be exercised quickly and deterministically.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Optional, Union

#: Inclusive lower sequence number.
SEQ_MIN = 0
#: Inclusive upper sequence number (the lab shrinks the space to 0..7).
SEQ_MAX = 7
#: Number of sequence values per generation.
SEQ_SPACE = SEQ_MAX - SEQ_MIN + 1
#: First generation used by every origin stream.
GEN_START = 0

NodeId = str
LinkId = str
StreamKey = tuple[NodeId, LinkId]


def stream_key(origin: NodeId, link_id: LinkId) -> StreamKey:
    """Canonical key of an advertisement stream: (origin node, link id)."""
    return (str(origin), str(link_id))


def key_to_str(key: StreamKey) -> str:
    return f"{key[0]}::{key[1]}"


def canonical_json(obj: Any) -> bytes:
    """Deterministic canonical JSON encoding used for content digests."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha16(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()[:16]


@dataclass(frozen=True)
class LinkState:
    """The link content carried by an advertisement.

    ``peer`` is the other endpoint of the link as seen by ``origin``.
    ``metric`` is the routing cost; ``up=False`` means the link is down and
    must not be used for route computation.
    """

    peer: NodeId
    metric: int = 1
    up: bool = True
    tags: tuple[str, ...] = field(default_factory=tuple)

    def canonical(self, origin: NodeId, link_id: LinkId, gen: int, seq: int) -> dict[str, Any]:
        return {
            "origin": origin,
            "link_id": link_id,
            "gen": gen,
            "seq": seq,
            "peer": self.peer,
            "metric": int(self.metric),
            "up": bool(self.up),
            "tags": list(self.tags),
        }


def content_digest(
    origin: NodeId,
    link_id: LinkId,
    gen: int,
    seq: int,
    state: LinkState,
) -> str:
    """Digest of the full advertisement content (identity + link state).

    The digest binds an acknowledgement to the exact bytes of an advertisement;
    two records with the same ``(origin, link, gen, seq)`` but different link
    state necessarily get different digests.
    """
    return _sha16(canonical_json(state.canonical(origin, link_id, gen, seq)))


@dataclass(frozen=True)
class Advertisement:
    """A link-state advertisement (LSA)."""

    origin: NodeId
    link_id: LinkId
    gen: int
    seq: int
    digest: str
    state: LinkState

    @property
    def key(self) -> StreamKey:
        return stream_key(self.origin, self.link_id)

    @classmethod
    def make(
        cls,
        origin: NodeId,
        link_id: LinkId,
        gen: int,
        seq: int,
        state: LinkState,
        *,
        digest_override: Optional[str] = None,
    ) -> "Advertisement":
        digest = digest_override or content_digest(
            origin, link_id, gen, seq, state
        )
        return cls(
            origin=origin,
            link_id=link_id,
            gen=gen,
            seq=seq,
            digest=digest,
            state=state,
        )

    def ref(self) -> "LsaRef":
        return LsaRef(
            origin=self.origin,
            link_id=self.link_id,
            gen=self.gen,
            seq=self.seq,
            digest=self.digest,
        )


@dataclass(frozen=True)
class LsaRef:
    """Triple + digest that an acknowledgement or summary entry points at."""

    origin: NodeId
    link_id: LinkId
    gen: int
    seq: int
    digest: str

    kind: str = "lsa"

    @property
    def key(self) -> StreamKey:
        return stream_key(self.origin, self.link_id)

    def identity(self) -> tuple[StreamKey, int, int]:
        """Identity excluding the content digest."""
        return (self.key, self.gen, self.seq)


def clear_digest(origin: NodeId, link_id: LinkId, gen: int) -> str:
    """Digest of a generation-clear record (deterministic, no clock)."""
    return _sha16(
        canonical_json(
            {"kind": "generation-clear", "origin": origin, "link_id": link_id, "gen": gen}
        )
    )


@dataclass(frozen=True)
class ClearRecord:
    """Control record published when a generation's seq space is exhausted.

    Receivers purge every in-use advertisement of this stream whose generation
    is ``<= gen`` and advance their clear watermark to ``gen``.
    """

    origin: NodeId
    link_id: LinkId
    gen: int
    digest: str

    @property
    def key(self) -> StreamKey:
        return stream_key(self.origin, self.link_id)

    @classmethod
    def make(cls, origin: NodeId, link_id: LinkId, gen: int) -> "ClearRecord":
        return cls(origin, link_id, gen, clear_digest(origin, link_id, gen))

    def ref(self) -> "ClearRef":
        return ClearRef(
            origin=self.origin, link_id=self.link_id, gen=self.gen, digest=self.digest
        )


@dataclass(frozen=True)
class ClearRef:
    """Acknowledgement target for a clear record."""

    origin: NodeId
    link_id: LinkId
    gen: int
    digest: str

    kind: str = "clear"

    @property
    def key(self) -> StreamKey:
        return stream_key(self.origin, self.link_id)

    def identity(self) -> tuple[StreamKey, int]:
        return (self.key, self.gen)


# ---------------------------------------------------------------------------
# Wire protocol payloads (all frozen, hashable where useful)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SummaryEntry:
    """One advertised current LSA reference inside a Summary."""

    ref: LsaRef


@dataclass(frozen=True)
class Watermark:
    """Clear watermark: generation ``gen`` of this stream has been cleared."""

    origin: NodeId
    link_id: LinkId
    gen: int
    clear_digest: Optional[str] = None

    @property
    def key(self) -> StreamKey:
        return stream_key(self.origin, self.link_id)


@dataclass(frozen=True)
class Summary:
    """Neighbour exchange payload: active refs plus clear watermarks."""

    refs: tuple[LsaRef, ...] = ()
    watermarks: tuple[Watermark, ...] = ()


@dataclass(frozen=True)
class SyncRequest:
    """Request for exact references missing after comparing summaries."""

    req_id: str
    wants: tuple[LsaRef, ...]


@dataclass(frozen=True)
class LsaMessage:
    """Full advertisement on the wire (flood or request response)."""

    ad: Advertisement


@dataclass(frozen=True)
class ClearMessage:
    """Generation-clear record on the wire."""

    rec: ClearRecord


@dataclass(frozen=True)
class AckPayload:
    """Acknowledgement pointing at either an LSA ref or a clear ref."""

    target: Union[LsaRef, ClearRef]


# Envelope payload alias used by the bus/lab.
WirePayload = Union[Summary, SyncRequest, LsaMessage, ClearMessage, AckPayload]


@dataclass(frozen=True)
class Event:
    """An ordered, observable occurrence in the lab."""

    seq: int
    tick: int
    kind: str
    node: Optional[str]
    detail: dict[str, Any] = field(default_factory=dict)

    def line(self) -> str:
        node = self.node or "-"
        return f"#{self.seq:04d} t={self.tick:<4} [{node:<4}] {self.kind}" + (
            f" {self._fmt_detail()}" if self.detail else ""
        )

    def _fmt_detail(self) -> str:
        parts = []
        for k, v in self.detail.items():
            if isinstance(v, dict):
                v = "{" + ",".join(f"{kk}={vv}" for kk, vv in v.items()) + "}"
            parts.append(f"{k}={v}")
        return " ".join(parts)


@dataclass(frozen=True)
class ConflictRecord:
    """Record of a same-(key,gen,seq) / different-digest collision."""

    key: StreamKey
    gen: int
    seq: int
    first_digest: str
    second_digest: str
    first_state: LinkState
    second_state: LinkState
    sources: tuple[str, ...]
    tick: int
    event_seq: int
