"""Offline compliance evaluation engine.

Evaluation is two-phase and strictly ordered by **event time**
(``ts_ns``, then ``seq``, then ``event_id``).  Neither the position of an event
in the input list nor its arrival order can influence a verdict:

Phase 1 - *pairing*
    Each confirmation is attached to exactly one still-valid request from the
    **opposite** endpoint that shares its correlation id.  Both directions of
    skew are handled with the single ``late_cap_ns`` knob:

    * in order (request first): valid while ``ack.ts - request.ts <= cap``;
    * out of order (confirmation first): the confirmation is *held*, and it
      pairs when the request appears provided
      ``request.ts - ack.ts <= cap``; past that it is blocked for good.

    Because event time only moves forward, a held confirmation that has fallen
    outside the cap can never be rescued by a later request, and a stale open
    request can never satisfy a later confirmation.  Requests are bucketed per
    ``(issuer, correlation_id)`` and confirmations always look at the opposite
    party's bucket, so two requests that share one correlation id on opposite
    sides are never confused.

Phase 2 - *quota*
    In the same event-time order, each paired confirmation is charged to the
    throttle rule effective at **its own** timestamp.  Each endpoint keeps its
    own counters.  The quota is a rolling one: a confirmation is admitted only
    if fewer than ``max_acks`` releases already exist in the lookback
    ``[ts - window_ns, ts]`` (clipped to the rule's start).  Throttled attempts
    are reported but consume no slot.

    Rule segments are judged purely on event time.  A confirmation delivered
    late - high ``seq``, old ``ts_ns`` - is charged to the old segment it
    belongs to and cannot leak into, or re-score, a newer segment's window.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

from .model import (
    FAILURE_MODE_CONFIRM_RELEASE_BLOCKED,
    FAILURE_MODE_QUOTA_EXCEEDED,
    SEVERITY_INFO,
    SEVERITY_VIOLATION,
    ComplianceConfig,
    ComplianceReport,
    Event,
    EventKind,
    EventState,
    Finding,
    Party,
    QuotaWindow,
    StepResult,
    WindowExhaustion,
    other_party,
)


def _sort_key(event: Event) -> Tuple[int, int, str]:
    return (event.ts_ns, event.seq, event.event_id)


def _fmt_ns(value: int) -> str:
    sign = "-" if value < 0 else ""
    value = abs(value)
    return f"{sign}{value // 1_000_000_000}.{value % 1_000_000_000:09d}s"


class _RequestRecord:
    __slots__ = ("event", "state", "ack_event_id")

    def __init__(self, event: Event) -> None:
        self.event = event
        self.state = EventState.ORPHAN  # provisional until an ack pairs
        self.ack_event_id: Optional[str] = None


class _AckRecord:
    __slots__ = (
        "event",
        "state",
        "request_event_id",
        "held",
        "note",
        "window",
        "window_ids",
    )

    def __init__(self, event: Event) -> None:
        self.event = event
        self.state = EventState.BLOCKED  # provisional
        self.request_event_id: Optional[str] = None
        self.held = False
        self.note = ""
        self.window: Optional[QuotaWindow] = None
        self.window_ids: Tuple[str, ...] = ()


class ComplianceChecker:
    """Reusable engine; one instance may evaluate any number of streams."""

    def __init__(self, config: ComplianceConfig) -> None:
        if not isinstance(config, ComplianceConfig):
            raise TypeError("config must be a ComplianceConfig")
        self.config = config

    def run(self, events: Iterable[Event]) -> ComplianceReport:
        ordered = self._prepare(events)
        requests, acks = self._pair(ordered)
        self._charge_quota(ordered, acks)
        return self._report(ordered, requests, acks)

    # ------------------------------------------------------------- input

    @staticmethod
    def _prepare(events: Iterable[Event]) -> List[Event]:
        if isinstance(events, (str, bytes)):
            raise TypeError("events must be an iterable of Event, not text")
        seen = set()
        materialized: List[Event] = []
        for event in events:
            if not isinstance(event, Event):
                raise TypeError(f"expected Event, got {type(event).__name__}")
            if event.event_id in seen:
                raise ValueError(f"duplicate event_id: {event.event_id}")
            seen.add(event.event_id)
            materialized.append(event)
        materialized.sort(key=_sort_key)
        return materialized

    # ----------------------------------------------------------- phase 1

    def _pair(
        self, ordered: List[Event]
    ) -> Tuple[Dict[str, _RequestRecord], Dict[str, _AckRecord]]:
        requests: Dict[str, _RequestRecord] = {}
        acks: Dict[str, _AckRecord] = {}
        # The single request still open per (issuer, correlation id).
        open_requests: Dict[Tuple[Party, str], _RequestRecord] = {}
        # Confirmations held per (sender, correlation id), in event-time order.
        held: Dict[Tuple[Party, str], List[_AckRecord]] = {}

        for event in ordered:
            corr = event.correlation_id
            if event.kind is EventKind.REQUEST:
                record = _RequestRecord(event)
                requests[event.event_id] = record
                # A re-issued request replaces any previously open request for
                # the same issuer + correlation id; the old one stays
                # unconfirmed (orphan) rather than being silently reusable.
                open_requests.pop((event.party, corr), None)
                paired_key = (other_party(event.party), corr)
                if not self._claim_held(event, held, paired_key, record):
                    open_requests[(event.party, corr)] = record
                continue

            record = _AckRecord(event)
            acks[event.event_id] = record
            peer_key = (other_party(event.party), corr)
            if self._claim_open_request(event, open_requests, peer_key, record):
                continue
            # No peer request available yet: hold it for the reorder water line.
            record.held = True
            held.setdefault((event.party, corr), []).append(record)

        # End of stream: held confirmations never saw a usable request.
        for bucket in held.values():
            for record in bucket:
                if record.state is EventState.BLOCKED and not record.note:
                    record.note = (
                        "held confirmation never saw a matching request from the "
                        "opposite endpoint within the late-arrival cap"
                    )
        return requests, acks

    def _claim_held(
        self,
        request_event: Event,
        held: Dict[Tuple[Party, str], List[_AckRecord]],
        paired_key: Tuple[Party, str],
        request_record: _RequestRecord,
    ) -> bool:
        """Let a newly arrived request satisfy the oldest viable held ack.

        Held confirmations are ordered by their own event time.  Those already
        outside the cap can never be rescued (later requests only make the gap
        larger), so they are blocked here; the first still-viable one pairs.
        Returns ``True`` when the request was consumed.
        """
        bucket = held.get(paired_key)
        if not bucket:
            return False
        bucket.sort(key=lambda record: _sort_key(record.event))
        cap = self.config.late_cap_ns
        matched: Optional[_AckRecord] = None
        remaining: List[_AckRecord] = []
        for ack_record in bucket:
            if matched is not None:
                remaining.append(ack_record)
                continue
            gap = request_event.ts_ns - ack_record.event.ts_ns
            if gap > cap:
                ack_record.state = EventState.BLOCKED
                ack_record.note = (
                    "out-of-order confirmation arrived "
                    f"{_fmt_ns(gap)} before its request, beyond the "
                    f"{_fmt_ns(cap)} late-arrival cap"
                )
                continue
            matched = ack_record
        if matched is not None:
            self._consume(request_record, matched)
        if remaining:
            held[paired_key] = remaining
        else:
            held.pop(paired_key, None)
        return matched is not None

    def _claim_open_request(
        self,
        ack_event: Event,
        open_requests: Dict[Tuple[Party, str], _RequestRecord],
        peer_key: Tuple[Party, str],
        ack_record: _AckRecord,
    ) -> bool:
        """Pair an in-order confirmation with the peer's open request.

        At most one request per ``(issuer, correlation id)`` is kept open - a
        re-issued request replaces the old one - so there is never any
        ambiguity about which request a confirmation fulfils.  If the open
        request is already past the cap it is dropped: event time is monotonic,
        so its age only grows and no later confirmation could use it either.
        """
        candidate = open_requests.get(peer_key)
        if candidate is None:
            return False
        if ack_event.ts_ns - candidate.event.ts_ns > self.config.late_cap_ns:
            open_requests.pop(peer_key, None)
            return False
        open_requests.pop(peer_key, None)
        self._consume(candidate, ack_record)
        return True

    @staticmethod
    def _consume(request_record: _RequestRecord, ack_record: _AckRecord) -> None:
        request_record.state = EventState.MATCHED
        request_record.ack_event_id = ack_record.event.event_id
        ack_record.request_event_id = request_record.event.event_id
        ack_record.state = EventState.RELEASED  # provisional; quota may revoke

    # ----------------------------------------------------------- phase 2

    def _charge_quota(
        self, ordered: List[Event], acks: Dict[str, _AckRecord]
    ) -> None:
        # (party, rule_id) -> released (ts_ns, event_id), in release order.
        charged: Dict[Tuple[Party, str], List[Tuple[int, str]]] = {}

        for event in ordered:
            if event.kind is not EventKind.ACK:
                continue
            record = acks[event.event_id]
            if record.request_event_id is None:
                continue  # blocked during pairing; never reaches quota

            rule = self.config.rule_at(event.party, event.ts_ns)
            if rule is None:
                record.state = EventState.RELEASED
                record.note = "no throttle segment governs this event time"
                continue
            start = rule.lookback_start(event.ts_ns)
            window = QuotaWindow(rule.rule_id, start, event.ts_ns)
            slots = charged.setdefault((event.party, rule.rule_id), [])
            included = [(ts, eid) for ts, eid in slots if ts >= start]
            if len(included) >= rule.max_acks:
                record.state = EventState.THROTTLED
                record.window = window
                record.window_ids = tuple(eid for _ts, eid in included)
                record.note = (
                    f"lookback [{_fmt_ns(start)}, {_fmt_ns(event.ts_ns)}] of rule "
                    f"{rule.rule_id!r} already holds {len(included)} of "
                    f"{rule.max_acks} releases"
                )
            else:
                record.state = EventState.RELEASED
                record.window = window
                record.window_ids = tuple(eid for _ts, eid in included)
                slots.append((event.ts_ns, event.event_id))

    # ------------------------------------------------------------ report

    def _report(
        self,
        ordered: List[Event],
        requests: Dict[str, _RequestRecord],
        acks: Dict[str, _AckRecord],
    ) -> ComplianceReport:
        steps: List[StepResult] = []
        findings: List[Finding] = []
        exhaustions: List[WindowExhaustion] = []
        final_states: Dict[str, EventState] = {}

        for event in ordered:
            if event.kind is EventKind.REQUEST:
                record = requests[event.event_id]
                steps.append(
                    StepResult(
                        event_id=event.event_id,
                        kind=event.kind,
                        party=event.party,
                        ts_ns=event.ts_ns,
                        state=record.state,
                        correlation_id=event.correlation_id,
                        paired_event_id=record.ack_event_id,
                        held=False,
                        quota_window=None,
                        window_event_ids=(),
                        note=(
                            "paired with confirmation"
                            if record.state is EventState.MATCHED
                            else "no confirmation ever paired with this request"
                        ),
                    )
                )
                final_states[event.event_id] = record.state
                continue

            record = acks[event.event_id]
            steps.append(
                StepResult(
                    event_id=event.event_id,
                    kind=event.kind,
                    party=event.party,
                    ts_ns=event.ts_ns,
                    state=record.state,
                    correlation_id=event.correlation_id,
                    paired_event_id=record.request_event_id,
                    held=record.held,
                    quota_window=record.window,
                    window_event_ids=record.window_ids,
                    note=record.note,
                )
            )
            final_states[event.event_id] = record.state
            findings.extend(self._ack_findings(record, exhaustions))

        orphan_ids = tuple(
            e.event_id
            for e in ordered
            if e.kind is EventKind.REQUEST
            and requests[e.event_id].state is EventState.ORPHAN
        )
        return ComplianceReport(
            config=self.config,
            steps=tuple(steps),
            order=tuple(e.event_id for e in ordered),
            final_states=final_states,
            orphan_request_ids=orphan_ids,
            exhaustions=tuple(exhaustions),
            findings=tuple(findings),
        )

    @staticmethod
    def _ack_findings(
        record: _AckRecord, exhaustions: List[WindowExhaustion]
    ) -> List[Finding]:
        event = record.event
        if record.state is EventState.THROTTLED:
            assert record.window is not None
            exhaustions.append(
                WindowExhaustion(
                    trigger_event_id=event.event_id,
                    party=event.party,
                    window=record.window,
                    event_ids=record.window_ids,
                )
            )
            return [
                Finding(
                    code=FAILURE_MODE_QUOTA_EXCEEDED,
                    severity=SEVERITY_VIOLATION,
                    event_id=event.event_id,
                    party=event.party,
                    detail=record.note,
                    window=record.window,
                    event_ids=record.window_ids,
                )
            ]
        if record.state is EventState.BLOCKED:
            return [
                Finding(
                    code=FAILURE_MODE_CONFIRM_RELEASE_BLOCKED,
                    severity=SEVERITY_VIOLATION,
                    event_id=event.event_id,
                    party=event.party,
                    detail=record.note
                    or "no valid request from the opposite endpoint",
                )
            ]
        if record.held:
            return [
                Finding(
                    code="reordered_confirmation_held",
                    severity=SEVERITY_INFO,
                    event_id=event.event_id,
                    party=event.party,
                    detail=(
                        "arrived before its request in event time and was held "
                        "until the request appeared within the late-arrival cap"
                    ),
                )
            ]
        return []


def check_compliance(
    events: Iterable[Event], config: ComplianceConfig
) -> ComplianceReport:
    """Evaluate ``events`` under ``config`` and return a full report."""
    return ComplianceChecker(config).run(events)
