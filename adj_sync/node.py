"""Synchronization node: LSDB, adjacency FSM, generation-clear procedure,
summary exchange, digest-bound acknowledgements and conflict quarantine."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Callable, Optional

from .bus import MessageBus, MessageEnvelope
from .clock import ControlledClock
from .model import (
    GEN_START,
    SEQ_MAX,
    AckPayload,
    Advertisement,
    ClearMessage,
    ClearRecord,
    ClearRef,
    ConflictRecord,
    Event,
    LsaMessage,
    LsaRef,
    LinkState,
    StreamKey,
    Summary,
    SyncRequest,
    Watermark,
    clear_digest,
    content_digest,
    key_to_str,
    stream_key,
)


class AdjState(str, Enum):
    DOWN = "down"
    EXCHANGING = "exchanging"
    SYNCED = "synced"


class EntryStatus(str, Enum):
    ACTIVE = "active"
    CONFLICTED = "conflicted"


@dataclass
class Adjacency:
    peer: str
    state: AdjState = AdjState.DOWN
    incarnation: int = 0
    peer_summary: Optional[Summary] = None


@dataclass
class LsaEntry:
    ad: Advertisement
    status: EntryStatus = EntryStatus.ACTIVE
    sources: set[str] = field(default_factory=set)
    first_seen_tick: int = 0
    last_seen_tick: int = 0
    conflict: Optional[ConflictRecord] = None


@dataclass(frozen=True)
class ClearWait:
    rec: ClearRecord
    awaiting: dict[str, int]  # peer -> adjacency incarnation at clear send
    confirmed: dict[str, int] = field(default_factory=dict)
    started_tick: int = 0


@dataclass
class OriginStream:
    key: StreamKey
    gen: int = GEN_START
    seq_next: int = 0
    phase: str = "normal"  # "normal" | "clearing"
    history: list[Advertisement] = field(default_factory=list)
    clear_records: list[ClearRecord] = field(default_factory=list)
    current_clear: Optional[ClearRecord] = None
    clear_wait: Optional[ClearWait] = None
    completed_waits: list[ClearWait] = field(default_factory=list)


@dataclass(frozen=True)
class SentRecord:
    """An item this node has actually sent; acknowledgements are validated
    against this ledger so an ACK can never point at an unknown triple."""

    ref: object
    kind: str  # "lsa" | "clear"
    tick: int
    recipients: frozenset[str]
    envelope_ids: frozenset[str]


@dataclass(frozen=True)
class PendingRequest:
    req_id: str
    peer: str
    wants: tuple[LsaRef, ...]
    tick: int


@dataclass(frozen=True)
class EdgeView:
    source: str
    target: str
    link_id: str
    metric: int
    up: bool
    gen: int
    seq: int
    digest: str


@dataclass(frozen=True)
class PendingItem:
    kind: str
    reason: str
    peer: Optional[str] = None
    ref: Optional[str] = None
    detail: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AckNotice:
    peer: str
    target: object
    reason: str
    tick: int
    expected: Optional[object] = None


class StreamClearingError(RuntimeError):
    """Raised when a new normal update is attempted while a clear is pending."""


def ref_dict(ref: object) -> dict[str, object]:
    if isinstance(ref, LsaRef):
        return {
            "kind": "lsa",
            "origin": ref.origin,
            "link_id": ref.link_id,
            "gen": ref.gen,
            "seq": ref.seq,
            "digest": ref.digest,
        }
    if isinstance(ref, ClearRef):
        return {
            "kind": "clear",
            "origin": ref.origin,
            "link_id": ref.link_id,
            "gen": ref.gen,
            "digest": ref.digest,
        }
    return {"repr": repr(ref)}


EmitFn = Callable[[str, str, dict[str, object]], Optional[Event]]


class SyncNode:
    """A single routing-lab node.

    The node is pure protocol state plus message handling; the :class:`Lab`
    owns the clock/bus and delivers envelopes to :meth:`handle`.
    """

    def __init__(
        self,
        name: str,
        bus: MessageBus,
        clock: ControlledClock,
        emit: Optional[EmitFn] = None,
    ) -> None:
        self.name = str(name)
        self.bus = bus
        self.clock = clock
        self.emit_cb: Optional[EmitFn] = emit

        # Link-state database keyed by (origin, link_id).
        self.lsdb: dict[StreamKey, LsaEntry] = {}
        # Highest generation known to have been cleared per stream.
        self.watermarks: dict[StreamKey, int] = {}
        self.watermark_digests: dict[StreamKey, str] = {}
        # Streams this node originates.
        self.streams: dict[StreamKey, OriginStream] = {}
        # Direct adjacencies keyed by peer name.
        self.adj: dict[str, Adjacency] = {}

        # ACK validation ledger.
        self.sent: dict[object, SentRecord] = {}
        self.ack_ledger: dict[object, dict[str, int]] = {}
        self.acks_sent: list[MessageEnvelope] = []

        # Outstanding sync requests this node sent.
        self.pending_requests: dict[str, PendingRequest] = {}
        self._req_counter = 0

        # Flood envelope ids per LSA identity, so a conflict can revoke copies
        # that are still queued and therefore block propagation of both copies.
        self.flood_envelopes: dict[tuple[StreamKey, int, int], set[str]] = {}

        # Observability / defensive records.
        self.conflicts: list[ConflictRecord] = []
        self.stale_acks: list[AckNotice] = []
        self.invalid_acks: list[AckNotice] = []
        self.mismatched_acks: list[AckNotice] = []
        self.stale_ads_after_clear: list[Advertisement] = []
        self.clear_log: list[ClearRecord] = []
        self.seen_clears: set[ClearRef] = set()
        self.events: list[Event] = []

    # -- event helper -------------------------------------------------------

    def _emit(self, kind: str, **detail: object) -> Optional[Event]:
        if self.emit_cb is None:
            return None
        ev = self.emit_cb(self.name, kind, detail)
        if ev is not None:
            self.events.append(ev)
        return ev

    @property
    def now(self) -> int:
        return self.clock.now

    # -- adjacency lifecycle -------------------------------------------------

    def on_link_up(self, peer: str) -> None:
        peer = str(peer)
        prev = self.adj.get(peer)
        incarnation = (prev.incarnation + 1) if prev else 1
        self.adj[peer] = Adjacency(
            peer=peer, state=AdjState.EXCHANGING, incarnation=incarnation
        )
        self._emit(
            "adjacency_up",
            peer=peer,
            incarnation=incarnation,
            link_up=self.bus.is_link_up(self.name, peer),
        )
        self._send_summary(peer)

    def on_link_down(self, peer: str) -> None:
        peer = str(peer)
        adj = self.adj.get(peer)
        incarnation = adj.incarnation if adj else 0
        if adj is not None:
            adj.state = AdjState.DOWN
        self._emit("adjacency_down", peer=peer, incarnation=incarnation)

        # Requests belonging to the old adjacency incarnation are abandoned;
        # the reconnected neighbour runs a fresh summary exchange.
        for rid in [rid for rid, req in self.pending_requests.items() if req.peer == peer]:
            self.pending_requests.pop(rid)

        # A neighbour that drops out of the synchronized set no longer counts
        # for the current clear wait; its later acknowledgement can only be
        # stale and is validated against completed/advanced state.
        for stream in self.streams.values():
            wait = stream.clear_wait
            if wait is not None and peer in wait.awaiting:
                old_inc = wait.awaiting.pop(peer)
                self._emit(
                    "clear_wait_peer_lost",
                    peer=peer,
                    gen=wait.rec.gen,
                    incarnation=old_inc,
                    remaining=sorted(wait.awaiting),
                )
                if not wait.awaiting:
                    self._complete_clear(stream)

    # -- summaries ------------------------------------------------------------

    def _summary_refs(self) -> tuple[LsaRef, ...]:
        refs = [
            entry.ad.ref()
            for entry in self.lsdb.values()
            if entry.status == EntryStatus.ACTIVE
        ]
        refs.sort(key=lambda r: (r.origin, r.link_id, r.gen, r.seq, r.digest))
        return tuple(refs)

    def _summary_watermarks(self) -> tuple[Watermark, ...]:
        wms = [
            Watermark(
                origin=key[0],
                link_id=key[1],
                gen=gen,
                clear_digest=self.watermark_digests.get(key),
            )
            for key, gen in self.watermarks.items()
        ]
        wms.sort(key=lambda w: (w.origin, w.link_id, w.gen))
        return tuple(wms)

    def build_summary(self) -> Summary:
        return Summary(refs=self._summary_refs(), watermarks=self._summary_watermarks())

    def _send_summary(self, peer: str) -> MessageEnvelope:
        summary = self.build_summary()
        env = self.bus.send(self.name, peer, summary, note="summary")
        self._emit(
            "summary_sent",
            peer=peer,
            msg=env.id,
            lsa_refs=len(summary.refs),
            watermarks=len(summary.watermarks),
        )
        return env

    def handle_summary(self, env: MessageEnvelope, summary: Summary) -> None:
        peer = env.src
        adj = self.adj.get(peer)
        if adj is None:
            # Defensive: a summary without a brought-up adjacency is ignored.
            self._emit("summary_without_adjacency", peer=peer)
            return
        adj.peer_summary = summary
        if adj.state == AdjState.DOWN:
            adj.state = AdjState.EXCHANGING
        self._emit(
            "summary_received",
            peer=peer,
            incarnation=adj.incarnation,
            lsa_refs=len(summary.refs),
            watermarks=len(summary.watermarks),
        )

        for wm in summary.watermarks:
            self._learn_watermark(wm, source=peer)

        wants: list[LsaRef] = []
        for ref in sorted(
            summary.refs,
            key=lambda r: (r.origin, r.link_id, r.gen, r.seq, r.digest),
        ):
            verdict = self._compare_ref(ref)
            if verdict in ("missing", "newer", "divergent"):
                wants.append(ref)
                self._emit(
                    "summary_gap",
                    peer=peer,
                    verdict=verdict,
                    ref=ref_dict(ref),
                )

        if wants:
            self._req_counter += 1
            req_id = f"req-{self.name}-{self._req_counter}"
            req = SyncRequest(req_id=req_id, wants=tuple(wants))
            self.pending_requests[req_id] = PendingRequest(
                req_id=req_id, peer=peer, wants=tuple(wants), tick=self.now
            )
            self.bus.send(self.name, peer, req, note="sync-request")
            self._emit(
                "sync_request_sent",
                peer=peer,
                req_id=req_id,
                wants=[ref_dict(r) for r in wants],
            )
        else:
            self._emit("summary_complete", peer=peer)
        self._maybe_mark_synced(peer)

    def _compare_ref(self, ref: LsaRef) -> str:
        entry = self.lsdb.get(ref.key)
        if entry is None:
            return "missing"
        cur = entry.ad
        if (ref.gen, ref.seq) > (cur.gen, cur.seq):
            return "newer"
        if (ref.gen, ref.seq) < (cur.gen, cur.seq):
            return "older"
        if ref.digest != cur.digest:
            return "divergent"
        return "equal"

    def _learn_watermark(self, wm: Watermark, source: str) -> None:
        key = wm.key
        old_gen = self.watermarks.get(key, -1)
        if wm.gen <= old_gen:
            return
        self.watermarks[key] = wm.gen
        if wm.clear_digest:
            self.watermark_digests[key] = wm.clear_digest
        purged: list[LsaRef] = []
        entry = self.lsdb.get(key)
        if entry is not None and entry.ad.gen <= wm.gen:
            self.lsdb.pop(key)
            self._cancel_floods_for_identity((key, entry.ad.gen, entry.ad.seq))
            purged.append(entry.ad.ref())
        self._emit(
            "watermark_learned",
            source=source,
            key=key_to_str(key),
            cleared_gen=wm.gen,
            purged=[ref_dict(r) for r in purged],
        )

    # -- requests -------------------------------------------------------------

    def handle_request(self, env: MessageEnvelope, req: SyncRequest) -> None:
        peer = env.src
        self._emit(
            "sync_request_received",
            peer=peer,
            req_id=req.req_id,
            count=len(req.wants),
        )
        for ref in req.wants:
            entry = self.lsdb.get(ref.key)
            if entry is None or entry.status == EntryStatus.CONFLICTED:
                self._emit(
                    "sync_want_unavailable",
                    peer=peer,
                    ref=ref_dict(ref),
                    reason="not-in-active-lsdb",
                )
                continue
            self._send_lsa(peer, entry.ad, flooded=False, note="request-response")

    def _resolve_pending_want(self, peer: str, ad: Advertisement) -> None:
        identity = (ad.key, ad.gen, ad.seq)
        for rid, preq in list(self.pending_requests.items()):
            if preq.peer != peer:
                continue
            remaining = tuple(
                r for r in preq.wants if (r.key, r.gen, r.seq) != identity
            )
            if len(remaining) == len(preq.wants):
                continue
            if remaining:
                self.pending_requests[rid] = replace(preq, wants=remaining)
            else:
                self.pending_requests.pop(rid)

    def _maybe_mark_synced(self, peer: str) -> None:
        adj = self.adj.get(peer)
        if adj is None or adj.state == AdjState.DOWN:
            return
        if adj.peer_summary is None:
            return
        if any(req.peer == peer for req in self.pending_requests.values()):
            return
        if adj.state != AdjState.SYNCED:
            adj.state = AdjState.SYNCED
            self._emit(
                "adjacency_synced", peer=peer, incarnation=adj.incarnation
            )
            # Re-emit a fresh summary at the sync boundary.  The initial
            # summary was a snapshot taken during EXCHANGING; an update
            # published in that window was not flooded (forwarding is gated on
            # SYNCED), so this second summary lets the peer request exactly
            # the references it missed.
            self._send_summary(peer)

    # -- sending LSA / clear / ack -------------------------------------------

    def _record_sent(self, ref: object, kind: str, peer: str, env_id: str) -> None:
        existing = self.sent.get(ref)
        if existing is None:
            self.sent[ref] = SentRecord(
                ref=ref,
                kind=kind,
                tick=self.now,
                recipients=frozenset({peer}),
                envelope_ids=frozenset({env_id}),
            )
        else:
            self.sent[ref] = replace(
                existing,
                recipients=existing.recipients | {peer},
                envelope_ids=existing.envelope_ids | {env_id},
            )

    def _send_lsa(
        self,
        peer: str,
        ad: Advertisement,
        *,
        flooded: bool,
        note: str = "lsa",
    ) -> MessageEnvelope:
        ref = ad.ref()
        env = self.bus.send(self.name, peer, LsaMessage(ad=ad), note=note)
        self._record_sent(ref, "lsa", peer, env.id)
        if flooded:
            self.flood_envelopes.setdefault(
                (ad.key, ad.gen, ad.seq), set()
            ).add(env.id)
        return env

    def _flood_lsa(self, ad: Advertisement, except_peer: Optional[str]) -> None:
        for peer, adj in sorted(self.adj.items()):
            if peer == except_peer:
                continue
            # Only fully synchronized neighbours participate in forwarding.
            if adj.state != AdjState.SYNCED:
                continue
            if not self.bus.is_link_up(self.name, peer):
                continue
            self._send_lsa(peer, ad, flooded=True, note="flood")

    def _send_clear(self, peer: str, rec: ClearRecord, note: str = "clear") -> MessageEnvelope:
        ref = rec.ref()
        env = self.bus.send(self.name, peer, ClearMessage(rec=rec), note=note)
        self._record_sent(ref, "clear", peer, env.id)
        return env

    def _cancel_floods_for_identity(
        self, identity: tuple[StreamKey, int, int]
    ) -> None:
        ids = self.flood_envelopes.pop(identity, set())
        for mid in ids:
            self.bus.cancel(mid)
        if ids:
            self._emit("flood_cancelled", identity=str(identity), messages=sorted(ids))

    # -- origin publication / generation clear -------------------------------

    def publish_origin(
        self, key: StreamKey, state: LinkState
    ) -> tuple[Optional[Advertisement], Optional[ClearRecord]]:
        """Publish the next normal update for an originated stream.

        Returns ``(ad, None)`` for a normal update or ``(None, clear_record)``
        when the 0..7 space is exhausted and the generation-clear procedure
        starts.  Raises :class:`StreamClearingError` while a clear is pending.
        """
        stream = self.streams.get(key)
        if stream is None:
            stream = OriginStream(key=key)
            self.streams[key] = stream
        if stream.phase == "clearing":
            raise StreamClearingError(
                f"stream {key_to_str(key)} gen {stream.gen} is clearing; "
                "wait for clear confirmations"
            )

        if stream.seq_next > SEQ_MAX:
            rec = self._start_clear(stream)
            return None, rec

        seq = stream.seq_next
        ad = Advertisement.make(key[0], key[1], stream.gen, seq, state)
        stream.seq_next += 1
        stream.history.append(ad)
        self.lsdb[key] = LsaEntry(
            ad=ad, status=EntryStatus.ACTIVE, sources=set(),
            first_seen_tick=self.now, last_seen_tick=self.now,
        )
        self._emit(
            "lsa_published",
            origin=key[0],
            link_id=key[1],
            gen=stream.gen,
            seq=seq,
            digest=ad.digest,
            peer=state.peer,
            metric=state.metric,
            up=state.up,
        )
        self._flood_lsa(ad, except_peer=None)
        return ad, None

    def _start_clear(self, stream: OriginStream) -> ClearRecord:
        key = stream.key
        rec = ClearRecord.make(key[0], key[1], stream.gen)
        stream.phase = "clearing"
        stream.current_clear = rec
        stream.clear_records.append(rec)

        # The origin itself advances its watermark and removes the generation
        # from its routing view while the clear is outstanding.
        self.watermarks[key] = max(self.watermarks.get(key, -1), rec.gen)
        self.watermark_digests[key] = rec.digest
        entry = self.lsdb.get(key)
        if entry is not None and entry.ad.gen <= rec.gen:
            self.lsdb.pop(key)
            self._cancel_floods_for_identity((key, entry.ad.gen, entry.ad.seq))

        awaiting = {
            peer: adj.incarnation
            for peer, adj in self.adj.items()
            if adj.state == AdjState.SYNCED and self.bus.is_link_up(self.name, peer)
        }
        wait = ClearWait(rec=rec, awaiting=dict(awaiting), started_tick=self.now)
        stream.clear_wait = wait
        self._emit(
            "clear_published",
            origin=key[0],
            link_id=key[1],
            gen=rec.gen,
            digest=rec.digest,
            awaiting=sorted(awaiting),
        )
        for peer in sorted(awaiting):
            self._send_clear(peer, rec)

        if not awaiting:
            # No currently synchronized neighbour: the clear is vacuously
            # complete and the next generation may start at seq 0.
            self._complete_clear(stream)
        return rec

    def _complete_clear(self, stream: OriginStream) -> None:
        wait = stream.clear_wait
        rec = stream.current_clear or (wait.rec if wait else None)
        if rec is None:
            return
        stream.clear_wait = None
        stream.current_clear = None
        stream.phase = "normal"
        old_gen = rec.gen
        stream.gen = old_gen + 1
        stream.seq_next = 0
        if wait is not None:
            stream.completed_waits.append(wait)
        self._emit(
            "generation_advanced",
            origin=rec.origin,
            link_id=rec.link_id,
            old_gen=old_gen,
            new_gen=stream.gen,
            confirmed=sorted(wait.confirmed) if wait else [],
            lost=sorted(wait.awaiting) if wait else [],
        )

    # -- inbound protocol messages ------------------------------------------

    def handle(self, env: MessageEnvelope) -> None:
        payload = env.payload
        if isinstance(payload, Summary):
            self.handle_summary(env, payload)
        elif isinstance(payload, SyncRequest):
            self.handle_request(env, payload)
        elif isinstance(payload, LsaMessage):
            self.handle_lsa(env, payload)
        elif isinstance(payload, ClearMessage):
            self.handle_clear(env, payload)
        elif isinstance(payload, AckPayload):
            self.handle_ack(env, payload)
        else:  # pragma: no cover - defensive
            raise TypeError(f"unknown payload {type(payload)!r}")

    def handle_lsa(self, env: MessageEnvelope, msg: LsaMessage) -> None:
        ad = msg.ad
        sender = env.src
        expected = content_digest(
            ad.origin, ad.link_id, ad.gen, ad.seq, ad.state
        )
        if ad.digest != expected:
            self._emit(
                "tampered_advertisement",
                sender=sender,
                ref=ref_dict(ad.ref()),
                claimed_digest=ad.digest,
                expected_digest=expected,
            )
            self.invalid_acks.append(
                AckNotice(peer=sender, target=ad.ref(), reason="digest-self-check-failed", tick=self.now)
            )
            return

        self._emit("lsa_received", sender=sender, ref=ref_dict(ad.ref()))
        self._ingest_ad(ad, source=sender)

        # Every well-formed LSA receipt is acknowledged with the exact
        # generation/sequence/digest triple.
        ack_env = self.bus.send(self.name, sender, AckPayload(target=ad.ref()), note="ack-lsa")
        self.acks_sent.append(ack_env)

        self._resolve_pending_want(sender, ad)
        self._maybe_mark_synced(sender)

    def _ingest_ad(self, ad: Advertisement, source: str) -> str:
        key = ad.key

        wm = self.watermarks.get(key, -1)
        if ad.gen <= wm:
            self.stale_ads_after_clear.append(ad)
            self._emit(
                "stale_ad_after_clear",
                source=source,
                ref=ref_dict(ad.ref()),
                watermark_gen=wm,
            )
            return "stale-clear"

        entry = self.lsdb.get(key)
        if entry is None:
            self.lsdb[key] = LsaEntry(
                ad=ad,
                status=EntryStatus.ACTIVE,
                sources={source} if source else set(),
                first_seen_tick=self.now,
                last_seen_tick=self.now,
            )
            self._emit("lsa_installed", ref=ref_dict(ad.ref()), source=source)
            self._flood_lsa(ad, except_peer=source)
            return "installed"

        cur = entry.ad
        if (ad.gen, ad.seq) > (cur.gen, cur.seq):
            self._cancel_floods_for_identity((key, cur.gen, cur.seq))
            self.lsdb[key] = LsaEntry(
                ad=ad,
                status=EntryStatus.ACTIVE,
                sources={source} if source else set(),
                first_seen_tick=entry.first_seen_tick,
                last_seen_tick=self.now,
            )
            self._emit(
                "lsa_replaced",
                old=ref_dict(cur.ref()),
                new=ref_dict(ad.ref()),
                source=source,
            )
            self._flood_lsa(ad, except_peer=source)
            return "replaced"

        if (ad.gen, ad.seq) < (cur.gen, cur.seq):
            self._emit(
                "older_ad_ignored",
                ref=ref_dict(ad.ref()),
                current=ref_dict(cur.ref()),
                source=source,
            )
            return "older"

        # Same generation and sequence number.
        if ad.digest == cur.digest:
            entry.sources.add(source)
            entry.last_seen_tick = self.now
            self._emit("duplicate_ad", ref=ref_dict(ad.ref()), source=source)
            return "duplicate"

        # Same (gen, seq) but different content: conflict.  Record it,
        # quarantine the stream entry, revoke queued copies and propagate
        # neither version further.
        record = ConflictRecord(
            key=key,
            gen=ad.gen,
            seq=ad.seq,
            first_digest=cur.digest,
            second_digest=ad.digest,
            first_state=cur.state,
            second_state=ad.state,
            sources=tuple(sorted(entry.sources | {source})),
            tick=self.now,
            event_seq=0,
        )
        self.conflicts.append(record)
        entry.status = EntryStatus.CONFLICTED
        entry.conflict = record
        entry.sources.add(source)
        entry.last_seen_tick = self.now
        self._cancel_floods_for_identity((key, ad.gen, ad.seq))
        ev = self._emit(
            "conflict_detected",
            key=key_to_str(key),
            gen=ad.gen,
            seq=ad.seq,
            first_digest=cur.digest,
            second_digest=ad.digest,
            sources=tuple(sorted(entry.sources)),
        )
        if ev is not None:
            object.__setattr__(record, "event_seq", ev.seq)
        return "conflict"

    def handle_clear(self, env: MessageEnvelope, msg: ClearMessage) -> None:
        rec = msg.rec
        sender = env.src
        if rec.digest != clear_digest(rec.origin, rec.link_id, rec.gen):
            self._emit(
                "clear_digest_mismatch",
                sender=sender,
                rec=ref_dict(rec.ref()),
                claimed=rec.digest,
                expected=clear_digest(rec.origin, rec.link_id, rec.gen),
            )
            return

        ref = rec.ref()
        self._emit("clear_received", sender=sender, rec=ref_dict(ref))

        if ref in self.seen_clears:
            self._emit("clear_duplicate", rec=ref_dict(ref), sender=sender)
        else:
            self.seen_clears.add(ref)
            self.clear_log.append(rec)
            self._apply_clear_record(rec, source=sender)
            # Flood the clear record onward to other synchronized neighbours.
            for peer, adj in sorted(self.adj.items()):
                if peer == sender or adj.state != AdjState.SYNCED:
                    continue
                if self.bus.is_link_up(self.name, peer):
                    self._send_clear(peer, rec)

        ack_env = self.bus.send(self.name, sender, AckPayload(target=ref), note="ack-clear")
        self.acks_sent.append(ack_env)

    def _apply_clear_record(self, rec: ClearRecord, source: str) -> None:
        key = rec.key
        old_gen = self.watermarks.get(key, -1)
        if rec.gen > old_gen:
            self.watermarks[key] = rec.gen
            self.watermark_digests[key] = rec.digest
        purged: list[LsaRef] = []
        entry = self.lsdb.get(key)
        if entry is not None and entry.ad.gen <= rec.gen:
            self.lsdb.pop(key)
            self._cancel_floods_for_identity((key, entry.ad.gen, entry.ad.seq))
            purged.append(entry.ad.ref())
        self._emit(
            "clear_applied",
            source=source,
            key=key_to_str(key),
            gen=rec.gen,
            purged=[ref_dict(r) for r in purged],
        )

    # -- acknowledgements ------------------------------------------------------

    def handle_ack(self, env: MessageEnvelope, ack: AckPayload) -> None:
        target = ack.target
        peer = env.src
        self._emit("ack_wire_received", peer=peer, target=ref_dict(target))

        if target in self.sent:
            self.ack_ledger.setdefault(target, {})[peer] = self.now
            self._emit("ack_accepted", peer=peer, target=ref_dict(target))
        else:
            match = self._find_sent_identity_match(target)
            if match is not None:
                notice = AckNotice(
                    peer=peer,
                    target=target,
                    reason="digest-mismatch",
                    tick=self.now,
                    expected=match.ref,
                )
                self.mismatched_acks.append(notice)
                self._emit(
                    "ack_digest_mismatch",
                    peer=peer,
                    received=ref_dict(target),
                    expected=ref_dict(match.ref),
                )
                return
            notice = AckNotice(
                peer=peer, target=target, reason="unknown-reference", tick=self.now
            )
            self.invalid_acks.append(notice)
            self._emit("invalid_ack", peer=peer, target=ref_dict(target), reason="unknown-reference")
            return

        if isinstance(target, ClearRef):
            self._handle_clear_confirm(target, peer)
        elif isinstance(target, LsaRef):
            stream = self.streams.get(target.key)
            if stream is not None and target.gen < stream.gen:
                notice = AckNotice(
                    peer=peer, target=target, reason="old-generation-lsa", tick=self.now
                )
                self.stale_acks.append(notice)
                self._emit(
                    "stale_ack",
                    peer=peer,
                    reason="old-generation-lsa",
                    target=ref_dict(target),
                    current_gen=stream.gen,
                )

    def _find_sent_identity_match(self, target: object) -> Optional[SentRecord]:
        for record in self.sent.values():
            ref = record.ref
            if isinstance(target, LsaRef) and isinstance(ref, LsaRef):
                if target.identity() == ref.identity():
                    return record
            elif isinstance(target, ClearRef) and isinstance(ref, ClearRef):
                if target.identity() == ref.identity():
                    return record
        return None

    def _handle_clear_confirm(self, ref: ClearRef, peer: str) -> None:
        stream = self.streams.get(ref.key)
        if stream is None:
            # This node only tracks clear-wait accounting for streams it
            # originates; the ack ledger still records the receipt.
            return

        wait = stream.clear_wait
        if wait is not None and wait.rec.gen == ref.gen and wait.rec.digest == ref.digest:
            if peer in wait.awaiting:
                wait.confirmed[peer] = self.now
                self._emit(
                    "clear_confirmed",
                    peer=peer,
                    gen=ref.gen,
                    confirmed=sorted(wait.confirmed),
                    awaiting=sorted(wait.awaiting),
                )
                if set(wait.confirmed).issuperset(set(wait.awaiting.keys())):
                    self._complete_clear(stream)
                return
            notice = AckNotice(
                peer=peer,
                target=ref,
                reason="peer-not-in-current-wait",
                tick=self.now,
            )
            self.stale_acks.append(notice)
            self._emit(
                "stale_ack",
                peer=peer,
                reason="peer-not-in-current-wait",
                target=ref_dict(ref),
                awaiting=sorted(wait.awaiting),
            )
            return

        # No matching active wait: the clear already completed (or never
        # existed on this incarnation).  The confirmation is old/stale and must
        # not restart or alter generation accounting.
        completed_gens = {w.rec.gen for w in stream.completed_waits}
        if ref.gen in completed_gens or stream.gen > ref.gen:
            reason = "clear-already-completed"
        else:
            reason = "no-active-clear"
        notice = AckNotice(peer=peer, target=ref, reason=reason, tick=self.now)
        self.stale_acks.append(notice)
        self._emit(
            "stale_ack",
            peer=peer,
            reason=reason,
            target=ref_dict(ref),
            current_gen=stream.gen,
            completed_gens=sorted(completed_gens),
        )

    # -- read-only views ------------------------------------------------------

    def usable_edges(self) -> list[EdgeView]:
        edges: list[EdgeView] = []
        for entry in self.lsdb.values():
            ad = entry.ad
            if entry.status != EntryStatus.ACTIVE:
                continue
            if not ad.state.up:
                continue
            edges.append(
                EdgeView(
                    source=ad.origin,
                    target=ad.state.peer,
                    link_id=ad.link_id,
                    metric=ad.state.metric,
                    up=ad.state.up,
                    gen=ad.gen,
                    seq=ad.seq,
                    digest=ad.digest,
                )
            )
        edges.sort(key=lambda e: (e.source, e.link_id, e.target))
        return edges

    def lsdb_views(self) -> list[dict[str, object]]:
        rows = []
        for key, entry in sorted(self.lsdb.items(), key=lambda kv: key_to_str(kv[0])):
            ad = entry.ad
            rows.append(
                {
                    "key": key_to_str(key),
                    "origin": ad.origin,
                    "link_id": ad.link_id,
                    "gen": ad.gen,
                    "seq": ad.seq,
                    "digest": ad.digest,
                    "peer": ad.state.peer,
                    "metric": ad.state.metric,
                    "up": ad.state.up,
                    "status": entry.status.value,
                    "sources": sorted(entry.sources),
                    "conflict_digests": (
                        [entry.conflict.first_digest, entry.conflict.second_digest]
                        if entry.conflict else None
                    ),
                }
            )
        return rows

    def pending_items(self) -> list[PendingItem]:
        items: list[PendingItem] = []
        for peer, adj in sorted(self.adj.items()):
            if adj.state == AdjState.EXCHANGING:
                items.append(
                    PendingItem(
                        kind="adjacency_exchanging",
                        reason="summary exchange / state catch-up not finished",
                        peer=peer,
                        detail={"incarnation": adj.incarnation},
                    )
                )
        for req in self.pending_requests.values():
            for ref in req.wants:
                items.append(
                    PendingItem(
                        kind="sync_request_outstanding",
                        reason="requested reference not yet received",
                        peer=req.peer,
                        ref=f"lsa {ref.origin}/{ref.link_id} g{ref.gen}s{ref.seq} {ref.digest}",
                        detail={"req_id": req.req_id},
                    )
                )
        for stream in self.streams.values():
            wait = stream.clear_wait
            if wait is not None:
                ref = wait.rec.ref()
                for peer in sorted(wait.awaiting):
                    items.append(
                        PendingItem(
                            kind="clear_confirm_wait",
                            reason="waiting for synchronized neighbour to confirm clear",
                            peer=peer,
                            ref=f"clear {ref.origin}/{ref.link_id} g{ref.gen} {ref.digest}",
                            detail={
                                "confirmed": sorted(wait.confirmed),
                                "awaiting": sorted(wait.awaiting),
                            },
                        )
                    )
        for conflict in self.conflicts:
            items.append(
                PendingItem(
                    kind="conflict_quarantine",
                    reason="same gen/seq with different digest; neither copy propagated",
                    ref=f"{key_to_str(conflict.key)} g{conflict.gen}s{conflict.seq}",
                    detail={
                        "first_digest": conflict.first_digest,
                        "second_digest": conflict.second_digest,
                        "sources": list(conflict.sources),
                    },
                )
            )
        for env in self.bus.pending(src=self.name, payload_type=AckPayload):
            items.append(
                PendingItem(
                    kind="ack_in_flight",
                    reason="acknowledgement sent but not yet delivered",
                    peer=env.dst,
                    ref=env.id,
                    detail={"payload": ref_dict(env.payload.target)},  # type: ignore[attr-defined]
                )
            )
        return items
