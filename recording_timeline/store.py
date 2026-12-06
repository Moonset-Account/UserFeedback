"""Session ledger: packet/control ingestion, timeline assembly, and export.

The ledger is the only stateful component.  Every reported artefact is
derived deterministically from retained ingestion records; a dispute is
never silently resolved.  Session ledgers are independent coordinate
systems.

Labelling precedence
--------------------
Inside a session's recorded domain ``[0, end)`` every sample receives
exactly one label, checked in this order:

1. ``CONTRADICTION`` - the sample lies in the union of the claims of a
   sequence number that was reused with different coverage.  The union
   is blocked conservatively because the sample's truth is unresolved.
   Contradiction outranks pause so a contested sample is never silently
   explained away by a pause.
2. ``PAUSE`` - the sample lies in an active pause interval for *this* session.
   Pause records explain only their own session's gaps.
3. ``COVERED`` - an accepted packet covers the sample.
4. ``NO_PACKET`` - none of the above, i.e. transport loss.

Audio that falls inside a pause is recorded as a ``PauseLeak`` and is
never exportable, and the exported ``COVERED`` spans are additionally
subtracted from the pause union as a belt-and-braces invariant.

Control-record authorization
----------------------------
A control record takes effect only when it carries a valid signature for
*its* session (``authenticated=True``).  Unauthenticated records are
retained as rejected records with a reason and never change the timeline;
``role`` is kept only for audit provenance.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

from . import model as m


def _ordered_union(*collections: Iterable[str]) -> Tuple[str, ...]:
    """Union of id collections, preserving first-seen order.

    Each argument is an iterable of strings; the result is a tuple of
    unique strings.  Callers must not pass bare strings (which would
    iterate character by character).
    """

    seen = set()
    out: List[str] = []
    for collection in collections:
        for item in collection:
            if item not in seen:
                seen.add(item)
                out.append(item)
    return tuple(out)


def _clip(span: Tuple[int, int], window: Tuple[int, int]) -> Optional[Tuple[int, int]]:
    start = max(span[0], window[0])
    end = min(span[1], window[1])
    if end <= start:
        return None
    return (start, end)


def _same_record_body(a: m.SignedControlRecord, b: m.SignedControlRecord) -> bool:
    return (
        a.kind == b.kind
        and a.session == b.session
        and a.role == b.role
        and a.pause_start == b.pause_start
        and a.pause_end == b.pause_end
        and a.end_position == b.end_position
        and a.reason == b.reason
        and a.authenticated == b.authenticated
    )


class SessionLedger:
    """Ingestion and reporting for one session coordinate system."""

    def __init__(self, session: str) -> None:
        if not isinstance(session, str) or not session:
            raise ValueError("session must be a non-empty str")
        self.session = session
        # seq -> retained claims (all of them, even disputed ones)
        self._claims: Dict[int, List[m.Packet]] = {}
        self._duplicates: List[m.DuplicateRecord] = []
        self._rejected_packets: List[m.RejectedPacket] = []
        # active records by id
        self._records: Dict[str, m.SignedControlRecord] = {}
        self._rejected_records: List[m.SignedControlRecord] = []
        self._conflicts: List[m.ControlConflict] = []

    # -- packet ingestion ---------------------------------------------------

    def add_packet(self, packet: m.Packet) -> m.PacketIngest:
        if not isinstance(packet, m.Packet):
            raise ValueError(f"expected Packet, got {type(packet).__name__}")
        if packet.session != self.session:
            raise ValueError(
                f"packet session {packet.session!r} does not match ledger "
                f"{self.session!r}"
            )
        if not packet.authenticated:
            reason = "packet failed authentication"
            self._rejected_packets.append(m.RejectedPacket(packet.packet_id, reason))
            return m.PacketIngest(packet, accepted=False, rejection=reason)

        prior = self._claims.get(packet.seq, [])
        for existing in prior:
            if existing.start == packet.start and existing.count == packet.count:
                # Identical authenticated identity: a retransmission, counted
                # exactly once.  ``payload`` is opaque provenance here and is
                # deliberately ignored for the count.
                self._duplicates.append(
                    m.DuplicateRecord(packet.packet_id, existing.packet_id)
                )
                return m.PacketIngest(
                    packet,
                    accepted=True,
                    duplicate=True,
                    duplicate_of=existing.packet_id,
                )

        disputed = bool(prior)
        if disputed:
            first = prior[0]
            self._conflicts.append(
                m.ControlConflict(
                    kind="sequence_dispute",
                    detail=(
                        f"seq {packet.seq} reused with different coverage: "
                        f"{m.span_repr(first.span)} vs {m.span_repr(packet.span)}"
                    ),
                    packet_ids=(first.packet_id, packet.packet_id),
                )
            )
        self._claims.setdefault(packet.seq, []).append(packet)
        return m.PacketIngest(packet, accepted=True, disputed=disputed)

    # -- control-record ingestion -------------------------------------------

    def add_control_record(self, record: m.SignedControlRecord) -> m.ControlIngest:
        if not isinstance(record, m.SignedControlRecord):
            raise ValueError(
                f"expected SignedControlRecord, got {type(record).__name__}"
            )
        if record.session != self.session:
            raise ValueError(
                f"control record session {record.session!r} does not match ledger "
                f"{self.session!r}"
            )

        active = self._records.get(record.record_id)
        if active is not None:
            if _same_record_body(active, record):
                return m.ControlIngest(
                    record, duplicate=True, duplicate_of=record.record_id
                )
            reason = "record_id reused with different content; the first copy is kept"
            self._conflicts.append(
                m.ControlConflict(
                    kind="record_id_conflict",
                    detail=reason,
                    record_ids=(record.record_id,),
                )
            )
            rejected = record.rejected_copy(reason)
            self._rejected_records.append(rejected)
            return m.ControlIngest(rejected)

        rejected_prior = next(
            (r for r in self._rejected_records if r.record_id == record.record_id),
            None,
        )
        if rejected_prior is not None and _same_record_body(rejected_prior, record):
            return m.ControlIngest(
                rejected_prior, duplicate=True, duplicate_of=record.record_id
            )

        reason = self._authorization_failure(record)
        if reason is not None:
            rejected = record.rejected_copy(reason)
            self._rejected_records.append(rejected)
            return m.ControlIngest(rejected)

        self._records[record.record_id] = record
        return m.ControlIngest(record)

    @staticmethod
    def _authorization_failure(record: m.SignedControlRecord) -> Optional[str]:
        if not record.authenticated:
            return "control record failed authentication"
        return None

    # -- derived control views ---------------------------------------------

    def _active_pauses(self) -> List[m.SignedControlRecord]:
        return sorted(
            (r for r in self._records.values() if r.kind == "pause"),
            key=lambda r: r.record_id,
        )

    def _active_ends(self) -> List[m.SignedControlRecord]:
        return sorted(
            (r for r in self._records.values() if r.kind == "end"),
            key=lambda r: r.record_id,
        )

    def _contested_sequences(self) -> List[int]:
        return sorted(seq for seq, claims in self._claims.items() if len(claims) > 1)

    def _end_position_conflict(self) -> Optional[m.ControlConflict]:
        ends = self._active_ends()
        positions = sorted({r.end_position for r in ends})
        if len(positions) > 1:
            return m.ControlConflict(
                kind="end_position_conflict",
                detail="signed end positions disagree: "
                + ", ".join(str(p) for p in positions),
                record_ids=tuple(r.record_id for r in ends),
            )
        return None

    # -- assembly -----------------------------------------------------------

    def domain(self) -> Tuple[int, int]:
        """Recorded extent ``[0, end)`` for this session.

        A signed end position, when present, bounds the timeline (the
        most conservative signed end wins).  Without one, the extent
        reaches the furthest retained packet claim.
        """

        ends = self._active_ends()
        if ends:
            end = min(r.end_position for r in ends)
        else:
            end = max(
                (p.end for claims in self._claims.values() for p in claims),
                default=0,
            )
        return (0, end)

    def _iter_claims(self) -> Iterable[m.Packet]:
        """Yield retained claims in a deterministic order."""

        for seq in sorted(self._claims):
            for packet in sorted(
                self._claims[seq], key=lambda p: (p.start, p.count, p.packet_id)
            ):
                yield packet

    def _clipped_claims(self, window: Tuple[int, int]):
        rows: List[Tuple[m.Packet, Tuple[int, int]]] = []
        for packet in self._iter_claims():
            clipped = _clip(packet.span, window)
            if clipped is not None:
                rows.append((packet, clipped))
        return rows

    def _pause_entries(self, window: Tuple[int, int]):
        entries: List[Tuple[Tuple[int, int], str]] = []
        for record in self._active_pauses():
            clipped = _clip(record.pause_span, window)
            if clipped is not None:
                entries.append((clipped, record.record_id))
        return entries

    def _pause_union(self, window: Tuple[int, int]) -> List[Tuple[int, int]]:
        return m.merge_spans(span for span, _ in self._pause_entries(window))

    def _contradiction_union(self, window: Tuple[int, int]) -> List[Tuple[int, int]]:
        spans = []
        for seq in self._contested_sequences():
            for packet in self._claims[seq]:
                clipped = _clip(packet.span, window)
                if clipped is not None:
                    spans.append(clipped)
        return m.merge_spans(spans)

    def _segments(self, window: Tuple[int, int]) -> Tuple[m.MarkerSegment, ...]:
        """Label every sample of ``window`` and merge into labelled segments."""

        pauses = self._pause_entries(window)
        pause_union = m.merge_spans(span for span, _ in pauses)
        contradictions = self._contradiction_union(window)
        claims = self._clipped_claims(window)
        contested_seq = set(self._contested_sequences())

        boundaries = {window[0], window[1]}
        for span, _rid in pauses:
            boundaries.update(span)
        for seq in self._contested_sequences():
            for packet in self._claims[seq]:
                clipped = _clip(packet.span, window)
                if clipped is not None:
                    boundaries.update(clipped)
        for _, span in claims:
            boundaries.update(span)
        boundaries = sorted(boundaries)

        segments: List[m.MarkerSegment] = []
        for start, end in zip(boundaries, boundaries[1:]):
            if end <= start:
                continue
            if any(s <= start < e for s, e in contradictions):
                issue = m.MarkerIssue.CONTRADICTION
                packets: Tuple[str, ...] = ()
                disputed_ids = _ordered_union(
                    [c.packet_id for c in self._claims_in(contested_seq, start)]
                )
                record_ids: Tuple[str, ...] = ()
            elif any(s <= start < e for s, e in pause_union):
                issue = m.MarkerIssue.PAUSE
                packets = ()
                disputed_ids = ()
                record_ids = _ordered_union(
                    [rid for span, rid in pauses if span[0] <= start < span[1]]
                )
            else:
                covering = [
                    packet for packet, span in claims if span[0] <= start < span[1]
                ]
                if covering:
                    issue = m.MarkerIssue.COVERED
                    packets = _ordered_union([p.packet_id for p in covering])
                    disputed_ids = ()
                    record_ids = ()
                else:
                    issue = m.MarkerIssue.NO_PACKET
                    packets = ()
                    disputed_ids = ()
                    record_ids = ()

            mergeable = (
                segments
                and segments[-1].issue is issue
                and segments[-1].end == start
            )
            if mergeable:
                prev = segments[-1]
                segments[-1] = m.MarkerSegment(
                    session=self.session,
                    start=prev.start,
                    end=end,
                    issue=issue,
                    packets=_ordered_union(list(prev.packets), list(packets)),
                    disputed_packet_ids=_ordered_union(
                        list(prev.disputed_packet_ids), list(disputed_ids)
                    ),
                    record_ids=_ordered_union(
                        list(prev.record_ids), list(record_ids)
                    ),
                )
            else:
                segments.append(
                    m.MarkerSegment(
                        session=self.session,
                        start=start,
                        end=end,
                        issue=issue,
                        packets=packets,
                        disputed_packet_ids=disputed_ids,
                        record_ids=record_ids,
                    )
                )
        return tuple(segments)

    def _claims_in(self, contested_seq: set, pos: int) -> List[m.Packet]:
        out: List[m.Packet] = []
        for seq in sorted(contested_seq):
            for packet in self._claims[seq]:
                if packet.start <= pos < packet.end:
                    out.append(packet)
        return out

    def _pause_leaks(self, window: Tuple[int, int]) -> List[m.PauseLeak]:
        leaks: List[m.PauseLeak] = []
        pauses = self._active_pauses()
        for packet in self._iter_claims():
            for record in pauses:
                pause_start, pause_end = record.pause_span
                overlap = _clip(
                    (max(packet.start, pause_start), min(packet.end, pause_end)),
                    window,
                )
                if overlap is None:
                    continue
                leaks.append(
                    m.PauseLeak(
                        packet_id=packet.packet_id,
                        packet_span=packet.span,
                        pause_span=(pause_start, pause_end),
                        overlap_span=overlap,
                        record_ids=(record.record_id,),
                    )
                )
        leaks.sort(key=lambda leak: (leak.overlap_span, leak.packet_id))
        return leaks

    # -- public reporting ---------------------------------------------------

    def report(self) -> m.TimelineReport:
        domain = self.domain()
        segments = self._segments(domain)
        contested = set(self._contested_sequences())
        ends = self._active_ends()

        packet_rows: List[m.PacketRecord] = []
        for seq in sorted(self._claims):
            for packet in self._claims[seq]:
                packet_rows.append(
                    m.PacketRecord(
                        packet_id=packet.packet_id,
                        seq=seq,
                        span=packet.span,
                        disputed=seq in contested,
                        beyond_end=packet.end > domain[1],
                    )
                )

        disputed_rows = [
            m.DisputedPacket(
                seq=seq,
                spans=tuple(p.span for p in self._claims[seq]),
                packet_ids=tuple(p.packet_id for p in self._claims[seq]),
            )
            for seq in sorted(contested)
        ]

        conflicts = list(self._conflicts)
        end_conflict = self._end_position_conflict()
        if end_conflict is not None:
            conflicts.append(end_conflict)

        effective_end = min((r.end_position for r in ends), default=None)

        return m.TimelineReport(
            session=self.session,
            domain=domain,
            end_signed=bool(ends),
            end_position=effective_end,
            end_record_ids=tuple(r.record_id for r in ends),
            segments=segments,
            packets=tuple(packet_rows),
            duplicates=tuple(self._duplicates),
            rejected_packets=tuple(self._rejected_packets),
            rejected_records=tuple(self._rejected_records),
            disputed=tuple(disputed_rows),
            control_conflicts=tuple(conflicts),
            pause_records=tuple(self._active_pauses()),
            pause_leaks=tuple(self._pause_leaks(domain)),
        )

    def export(self, start: int, end: int) -> m.ExportManifest:
        if isinstance(start, bool) or not isinstance(start, int):
            raise ValueError("export start must be a plain int")
        if isinstance(end, bool) or not isinstance(end, int):
            raise ValueError("export end must be a plain int")
        if start < 0 or end < 0:
            raise ValueError("export window bounds must be >= 0")
        if end < start:
            raise ValueError(
                f"export window end must be >= start, got [{start}, {end})"
            )

        domain = self.domain()
        if start > domain[1] or end > domain[1]:
            raise m.ExportRefused(
                m.ExportFailureKind.BEYOND_RECORDED_TIMELINE,
                f"export window {m.span_repr((start, end))} lies outside recorded "
                f"timeline {m.span_repr(domain)}",
            )

        window = (start, end)
        segments = self._segments(window)
        # Belt-and-braces: COVERED segments never overlap a pause by
        # construction, but subtract the pause union anyway so audio inside
        # an authorized pause can never appear in an export entry.
        pause_union = self._pause_union(window)

        export_segments: List[m.ExportSegment] = []
        for segment in segments:
            evidence: List[m.PacketEvidence] = []
            if segment.issue is m.MarkerIssue.COVERED:
                allowed_pieces = m.subtract_spans(
                    [(segment.start, segment.end)], pause_union
                )
                # packet_id -> (source_span, list of exported sub-spans)
                contributions: Dict[str, Tuple[Tuple[int, int], List[Tuple[int, int]]]] = {}
                for piece in allowed_pieces:
                    covering = sorted(
                        (
                            packet
                            for packet in self._iter_claims()
                            if packet.packet_id in segment.packets
                            and packet.start < piece[1]
                            and piece[0] < packet.end
                        ),
                        key=lambda p: (p.start, p.count, p.packet_id),
                    )
                    if not covering:
                        continue
                    # Partition the piece at every packet boundary, then
                    # assign each resulting sub-interval to the
                    # earliest-ordered packet covering it - deterministic
                    # provenance even when unrelated packets overlap.
                    cuts = {piece[0], piece[1]}
                    for packet in covering:
                        cuts.add(max(packet.start, piece[0]))
                        cuts.add(min(packet.end, piece[1]))
                    cuts = sorted(cuts)
                    for sub_start, sub_end in zip(cuts, cuts[1:]):
                        if sub_end <= sub_start:
                            continue
                        owner = next(
                            p for p in covering if p.start <= sub_start < p.end
                        )
                        source, pieces = contributions.setdefault(
                            owner.packet_id, (owner.span, [])
                        )
                        pieces.append((sub_start, sub_end))
                for packet_id, (source, pieces) in contributions.items():
                    for span in m.merge_spans(pieces):
                        evidence.append(
                            m.PacketEvidence(
                                packet_id=packet_id,
                                source_span=source,
                                span=span,
                            )
                        )
            evidence.sort(key=lambda ev: (ev.span, ev.packet_id))
            export_segments.append(
                m.ExportSegment(
                    session=self.session,
                    start=segment.start,
                    end=segment.end,
                    issue=segment.issue,
                    evidence=tuple(evidence),
                    disputed_packet_ids=segment.disputed_packet_ids,
                    record_ids=segment.record_ids,
                )
            )

        return m.ExportManifest(
            session=self.session,
            window=window,
            domain=domain,
            segments=tuple(export_segments),
        )


class TimelineLedger:
    """Top-level registry keyed by session."""

    def __init__(self) -> None:
        self._sessions: Dict[str, SessionLedger] = {}

    def session(self, session: str) -> SessionLedger:
        if not isinstance(session, str) or not session:
            raise ValueError("session must be a non-empty str")
        ledger = self._sessions.get(session)
        if ledger is None:
            ledger = SessionLedger(session)
            self._sessions[session] = ledger
        return ledger

    def add_packet(self, packet: m.Packet) -> m.PacketIngest:
        if not isinstance(packet, m.Packet):
            raise ValueError(f"expected Packet, got {type(packet).__name__}")
        return self.session(packet.session).add_packet(packet)

    def add_control_record(self, record: m.SignedControlRecord) -> m.ControlIngest:
        if not isinstance(record, m.SignedControlRecord):
            raise ValueError(
                f"expected SignedControlRecord, got {type(record).__name__}"
            )
        return self.session(record.session).add_control_record(record)

    def report(self, session: str) -> m.TimelineReport:
        if session not in self._sessions:
            raise m.UnknownSession(session)
        return self._sessions[session].report()

    def export(self, session: str, start: int, end: int) -> m.ExportManifest:
        if session not in self._sessions:
            raise m.UnknownSession(session)
        return self._sessions[session].export(start, end)

    def sessions(self) -> Tuple[str, ...]:
        return tuple(sorted(self._sessions))

    def pause_leaks(self, session: str) -> Tuple[m.PauseLeak, ...]:
        return self.report(session).pause_leaks
