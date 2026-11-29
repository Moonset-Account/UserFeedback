"""Data model for the offline confirmation-pacing compliance checker.

All timestamps are integer nanoseconds since the Unix epoch (``time.time_ns()``
compatible).  Integers are deliberate: window boundaries are compared exactly
and must never suffer from float drift.

Vocabulary (normative definition in ``README.md``):

* a *request* is one endpoint asking its peer to confirm something;
* a *confirmation* (ack) is one endpoint confirming; it must pair with a
  still-valid request issued by the **opposite** endpoint under the same
  correlation id;
* a confirmation whose event time precedes its request is out of order; it is
  held pending and may only pair while the late-arrival cap allows;
* every released confirmation consumes one slot of its sender's rolling quota
  under the throttle rule effective at the confirmation's own event time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

SECONDS_NS = 1_000_000_000
MINUTE_NS = 60 * SECONDS_NS


class Party(str, Enum):
    """The two endpoints of the call."""

    CALLER = "caller"
    CALLEE = "callee"


def other_party(party: Party) -> Party:
    """Return the opposite endpoint."""
    return Party.CALLEE if party is Party.CALLER else Party.CALLER


class EventKind(str, Enum):
    """What an event represents."""

    REQUEST = "request"
    ACK = "ack"


class EventState(str, Enum):
    """Disposition of one event after a complete offline evaluation."""

    MATCHED = "matched"      # request: fulfilled by exactly one confirmation
    ORPHAN = "orphan"        # request: no confirmation ever paired with it
    RELEASED = "released"    # ack: paired and admitted by its sender's quota
    THROTTLED = "throttled"  # ack: paired but its quota window was full
    BLOCKED = "blocked"      # ack: no valid peer request was ever available


ACK_EVENT_STATES = frozenset(
    {
        EventState.RELEASED,
        EventState.THROTTLED,
        EventState.BLOCKED,
    }
)
REQUEST_EVENT_STATES = frozenset({EventState.MATCHED, EventState.ORPHAN})

FAILURE_MODE_CONFIRM_RELEASE_BLOCKED = "confirm_release_blocked"
FAILURE_MODE_QUOTA_EXCEEDED = "quota_exceeded"

SEVERITY_VIOLATION = "violation"
SEVERITY_INFO = "info"


@dataclass(frozen=True)
class Event:
    """One observation in the two-sided event stream.

    ``seq`` records the order in which the extractor received the event, which
    may differ from event time because the two endpoints' clocks and the relay
    path deliver asynchronously.  Truth is defined by
    ``(ts_ns, seq, event_id)``: the checker sorts its input, so both list
    position and ``seq`` only ever break ties between identical timestamps.
    A shuffled input must always produce the same report.
    """

    event_id: str
    kind: EventKind
    party: Party
    ts_ns: int
    correlation_id: str
    seq: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, str) or not self.event_id:
            raise ValueError("event_id must be a non-empty string")
        if not isinstance(self.correlation_id, str) or not self.correlation_id:
            raise ValueError("correlation_id must be a non-empty string")
        if not isinstance(self.kind, EventKind):
            raise TypeError("kind must be an EventKind")
        if not isinstance(self.party, Party):
            raise TypeError("party must be a Party")
        if not isinstance(self.ts_ns, int) or isinstance(self.ts_ns, bool):
            raise TypeError("ts_ns must be an int")
        if not isinstance(self.seq, int) or isinstance(self.seq, bool):
            raise TypeError("seq must be an int")


@dataclass(frozen=True)
class ThrottleRule:
    """A rolling per-endpoint confirmation quota for one time segment.

    At most ``max_acks`` confirmations may be *released* in any lookback of
    ``window_ns`` measured from a confirmation's own event time.  The lookback
    is the closed interval ``[max(ts - window_ns, effective_from_ns), ts]``:
    a release exactly ``window_ns`` earlier still counts, and a lookback never
    reaches back before the rule became effective.

    A rule governs events whose ``ts_ns`` fall in
    ``[effective_from_ns, effective_to_ns)``.  Segments are disjoint, so every
    segment starts with a clean quota.  A delayed acknowledgement whose event
    time lies inside a retired segment is judged by *that* segment's rule and
    charged to *that* segment's lookbacks; it never touches a newer segment and
    never re-scores a release already decided at an earlier event time.
    """

    rule_id: str
    window_ns: int
    max_acks: int
    effective_from_ns: int
    effective_to_ns: Optional[int] = None

    def __post_init__(self) -> None:
        if not isinstance(self.rule_id, str) or not self.rule_id:
            raise ValueError("rule_id must be a non-empty string")
        if not isinstance(self.window_ns, int) or isinstance(self.window_ns, bool):
            raise TypeError("window_ns must be an int")
        if self.window_ns <= 0:
            raise ValueError("window_ns must be positive")
        if not isinstance(self.max_acks, int) or isinstance(self.max_acks, bool):
            raise TypeError("max_acks must be an int")
        if self.max_acks <= 0:
            raise ValueError("max_acks must be positive")
        if not isinstance(self.effective_from_ns, int):
            raise TypeError("effective_from_ns must be an int")
        if self.effective_to_ns is not None:
            if not isinstance(self.effective_to_ns, int):
                raise TypeError("effective_to_ns must be an int")
            if self.effective_to_ns <= self.effective_from_ns:
                raise ValueError("effective_to_ns must be after effective_from_ns")

    def is_effective_at(self, ts_ns: int) -> bool:
        if ts_ns < self.effective_from_ns:
            return False
        if self.effective_to_ns is not None and ts_ns >= self.effective_to_ns:
            return False
        return True

    def lookback_start(self, ts_ns: int) -> int:
        """Inclusive start of the rolling lookback ending at ``ts_ns``."""
        return max(ts_ns - self.window_ns, self.effective_from_ns)


@dataclass(frozen=True)
class ComplianceConfig:
    """Tunables of one offline evaluation run.

    ``late_cap_ns``
        The late-arrival cap, also used as the reorder water line.

        * *Request validity*: an in-order confirmation may pair with a peer
          request only while ``ack.ts - request.ts <= late_cap_ns``.
        * *Out-of-order arrival*: a confirmation whose event time precedes its
          request is held pending.  When the request finally appears at
          ``request.ts`` it may still satisfy the held confirmation as long as
          ``request.ts - ack.ts <= late_cap_ns``; otherwise the confirmation is
          blocked.

    A party absent from ``rules_by_party`` (or mapped to an empty sequence) is
    not throttled at all - this models a maintenance round in which only one
    endpoint is paced.  For a party that has rules, only the declared segments
    govern: an event before the first ``effective_from_ns`` or after the last
    ``effective_to_ns`` (or in a gap between segments) is likewise unthrottled.
    """

    rules_by_party: dict = field(default_factory=dict)
    late_cap_ns: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.late_cap_ns, int) or isinstance(self.late_cap_ns, bool):
            raise TypeError("late_cap_ns must be an int")
        if self.late_cap_ns < 0:
            raise ValueError("late_cap_ns must be >= 0")
        cleaned = {}
        seen_ids = set()
        for party, rules in dict(self.rules_by_party).items():
            if not isinstance(party, Party):
                raise TypeError("rules_by_party keys must be Party values")
            ordered = sorted(
                rules,
                key=lambda r: (r.effective_from_ns, r.effective_to_ns or 0, r.rule_id),
            )
            previous = None
            for rule in ordered:
                if not isinstance(rule, ThrottleRule):
                    raise TypeError("rules_by_party values must be ThrottleRule")
                if rule.rule_id in seen_ids:
                    raise ValueError(f"duplicate throttling rule id: {rule.rule_id}")
                seen_ids.add(rule.rule_id)
                if previous is not None:
                    if previous.effective_to_ns is None:
                        raise ValueError(
                            f"rule {previous.rule_id} is open ended and overlaps "
                            f"{rule.rule_id}"
                        )
                    if previous.effective_to_ns > rule.effective_from_ns:
                        raise ValueError(
                            f"rules {previous.rule_id} and {rule.rule_id} overlap"
                        )
                previous = rule
            cleaned[party] = tuple(ordered)
        object.__setattr__(self, "rules_by_party", cleaned)

    def rules_for(self, party: Party) -> tuple:
        return self.rules_by_party.get(party, ())

    def is_throttled(self, party: Party) -> bool:
        return bool(self.rules_for(party))

    def rule_at(self, party: Party, ts_ns: int) -> Optional[ThrottleRule]:
        for rule in self.rules_for(party):
            if rule.is_effective_at(ts_ns):
                return rule
        return None


@dataclass(frozen=True)
class QuotaWindow:
    """One concrete rolling lookback, expressed in event time.

    ``start_ns`` is inclusive and clipped to the rule's ``effective_from_ns``;
    ``end_ns`` is the triggering event's own timestamp and is also inclusive.
    """

    rule_id: str
    start_ns: int
    end_ns: int

    @property
    def duration_ns(self) -> int:
        return self.end_ns - self.start_ns


@dataclass(frozen=True)
class WindowExhaustion:
    """One quota exhaustion, attributable to a single triggering event.

    ``event_ids`` are the confirmations already released in that lookback, in
    release order.  The triggering confirmation is deliberately not included:
    it was refused, not counted.
    """

    trigger_event_id: str
    party: Party
    window: QuotaWindow
    event_ids: tuple

    @property
    def count(self) -> int:
        return len(self.event_ids)


@dataclass(frozen=True)
class Finding:
    """One compliance observation tied to a single event."""

    code: str
    severity: str
    event_id: str
    party: Party
    detail: str
    window: Optional[QuotaWindow] = None
    event_ids: tuple = ()


@dataclass(frozen=True)
class StepResult:
    """What one input event ended up doing, in evaluation order."""

    event_id: str
    kind: EventKind
    party: Party
    ts_ns: int
    state: EventState
    correlation_id: str
    paired_event_id: Optional[str]
    held: bool
    quota_window: Optional[QuotaWindow]
    window_event_ids: tuple
    note: str = ""


@dataclass(frozen=True)
class ComplianceReport:
    """Full report returned by :func:`check_compliance`.

    ``steps`` is in evaluation order, i.e. the ``(ts_ns, seq, event_id)`` order
    of the input.  ``window_event_ids`` in each step lists the confirmations
    already released inside that step's lookback at decision time; the
    triggering event itself is never listed.
    """

    config: ComplianceConfig
    steps: tuple
    order: tuple
    final_states: dict
    orphan_request_ids: tuple
    exhaustions: tuple
    findings: tuple

    @property
    def errors(self) -> tuple:
        return tuple(f for f in self.findings if f.severity == SEVERITY_VIOLATION)

    @property
    def is_compliant(self) -> bool:
        return not self.errors

    def find(self, event_id: str) -> StepResult:
        for step in self.steps:
            if step.event_id == event_id:
                return step
        raise KeyError(event_id)

    def findings_for(self, event_id: str) -> tuple:
        return tuple(f for f in self.findings if f.event_id == event_id)

    def has_error(self, event_id: str) -> bool:
        """True when ``event_id`` carries a violation-severity finding."""
        return any(
            f.event_id == event_id and f.severity == SEVERITY_VIOLATION
            for f in self.findings
        )


    def releases(self, party: Optional[Party] = None) -> tuple:
        """Event ids of every released confirmation, optionally per party."""
        return tuple(
            s.event_id
            for s in self.steps
            if s.state is EventState.RELEASED
            and (party is None or s.party is party)
        )
