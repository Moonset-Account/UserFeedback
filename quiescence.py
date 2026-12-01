"""Distributed quiescence (termination) detection for an event bus.

After a round of rule evaluation, the event bus must give its caller a
receipt that *all* derived work has been processed.  This module implements
a detector that decides, purely from the events each node has received so
far and from metadata carried on the messages, when it is safe to promise
the initiator that a round is quiescent.

Model
-----
* Participants (nodes) exchange *work messages*.  Every message carries a
  unique id, a round number, a source, a destination and an optional parent
  id (the message whose processing derived it).
* Messages and acknowledgements may be reordered and redelivered.  Each
  physical copy is identified by ``(msg_id, copy)``; duplicate observations
  of the same copy are de-duplicated.
* An acknowledgement for a copy may be observed *before* the corresponding
  redelivered copy is observed; the ack still counts as returned work.
* Processing a work message may derive child messages (``Send`` events
  whose ``parent`` is the message being processed), forming a causal tree.
* A node turns idle, may be re-awakened later by an in-flight message, and
  may turn idle again any number of times.
* Rounds are isolated: state, causal links and quiescence are tracked per
  round, and a message may only reference a parent from the same round.

Quiescence of a round holds exactly when every participant is idle in that
round *and* every sent copy of every message in that round has been
acknowledged (no unreturned work anywhere in the causal tree).  The
detector is incremental: the decision after each event depends only on the
prefix of the trace observed so far, never on future deliveries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Hashable, Iterable, Sequence

__all__ = [
    "TraceError",
    "Send",
    "Deliver",
    "Ack",
    "Idle",
    "QuiescenceDetector",
    "TraceReport",
    "check_trace",
    "first_quiescence_event",
    "enumerate_delivery_orders",
    "parent_dependencies",
    "MAX_ENUMERATED_MESSAGES",
]

#: Maximum number of work messages for which delivery orders are enumerated.
MAX_ENUMERATED_MESSAGES = 6


class TraceError(Exception):
    """A trace event is inconsistent with the events observed so far."""


# ---------------------------------------------------------------------------
# Trace events
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Send:
    """One copy of a work message was sent (initial send or redelivery)."""

    msg_id: str
    round: int
    src: str
    dst: str
    parent: str | None = None
    copy: int = 0


@dataclass(frozen=True)
class Deliver:
    """One copy of a work message was delivered to its destination."""

    msg_id: str
    copy: int = 0


@dataclass(frozen=True)
class Ack:
    """An acknowledgement for one copy of a work message was observed."""

    msg_id: str
    copy: int = 0


@dataclass(frozen=True)
class Idle:
    """A node reports that it holds no local work for the given round."""

    node: str
    round: int


Event = Send | Deliver | Ack | Idle


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


@dataclass
class _MessageState:
    msg_id: str
    round: int
    src: str
    dst: str
    parent: str | None
    sent: set[int] = field(default_factory=set)
    delivered: set[int] = field(default_factory=set)
    acked: set[int] = field(default_factory=set)


@dataclass
class _RoundState:
    messages: dict[str, _MessageState] = field(default_factory=dict)
    active: set[str] = field(default_factory=set)


class QuiescenceDetector:
    """Incremental quiescence detector fed one trace event at a time."""

    def __init__(self, participants: Iterable[str], initiator: str) -> None:
        participants = frozenset(participants)
        if not participants:
            raise ValueError("at least one participant is required")
        if initiator not in participants:
            raise ValueError(f"initiator {initiator!r} is not a participant")
        self.participants: frozenset[str] = participants
        self.initiator: str = initiator
        self._rounds: dict[int, _RoundState] = {}
        self.events_seen: int = 0

    # -- event application -------------------------------------------------

    def apply(self, event: Event) -> None:
        """Advance the detector with one observed event.

        Raises :class:`TraceError` if the event contradicts the events
        observed so far.  Duplicate observations of the same copy (send,
        delivery or ack) are de-duplicated silently.
        """
        if isinstance(event, Send):
            self._apply_send(event)
        elif isinstance(event, Deliver):
            self._apply_deliver(event)
        elif isinstance(event, Ack):
            self._apply_ack(event)
        elif isinstance(event, Idle):
            self._apply_idle(event)
        else:
            raise TraceError(f"unknown event type: {event!r}")
        self.events_seen += 1

    def _round_state(self, round: int) -> _RoundState:
        return self._rounds.setdefault(round, _RoundState())

    def _apply_send(self, event: Send) -> None:
        for node in (event.src, event.dst):
            if node not in self.participants:
                raise TraceError(
                    f"send of {event.msg_id!r} involves unknown node {node!r}"
                )
        rs = self._round_state(event.round)
        state = rs.messages.get(event.msg_id)
        if state is None:
            if event.parent is not None and event.parent not in rs.messages:
                raise TraceError(
                    f"message {event.msg_id!r} references parent "
                    f"{event.parent!r} not yet sent in round {event.round}"
                )
            state = _MessageState(
                msg_id=event.msg_id,
                round=event.round,
                src=event.src,
                dst=event.dst,
                parent=event.parent,
            )
            rs.messages[event.msg_id] = state
        else:
            if (
                state.src != event.src
                or state.dst != event.dst
                or state.parent != event.parent
            ):
                raise TraceError(
                    f"conflicting metadata for message {event.msg_id!r}"
                )
        state.sent.add(event.copy)
        # Sending (or re-sending) means the sender holds live work.
        rs.active.add(event.src)

    def _message(self, msg_id: str) -> _MessageState:
        for rs in self._rounds.values():
            state = rs.messages.get(msg_id)
            if state is not None:
                return state
        raise TraceError(f"event references unknown message {msg_id!r}")

    def _apply_deliver(self, event: Deliver) -> None:
        state = self._message(event.msg_id)
        if event.copy not in state.sent:
            raise TraceError(
                f"copy {event.copy} of {event.msg_id!r} delivered before "
                "being sent"
            )
        state.delivered.add(event.copy)
        # A delivery (even of a duplicate copy) wakes the destination.
        self._rounds[state.round].active.add(state.dst)

    def _apply_ack(self, event: Ack) -> None:
        state = self._message(event.msg_id)
        if event.copy not in state.sent:
            raise TraceError(
                f"copy {event.copy} of {event.msg_id!r} acked before being "
                "sent"
            )
        # An ack may legitimately be observed before the corresponding
        # (redelivered) copy is observed; it still returns the work.
        state.acked.add(event.copy)

    def _apply_idle(self, event: Idle) -> None:
        if event.node not in self.participants:
            raise TraceError(f"idle report from unknown node {event.node!r}")
        self._round_state(event.round).active.discard(event.node)

    # -- queries ------------------------------------------------------------

    def has_activity(self, round: int) -> bool:
        """True if any event touching ``round`` has been observed."""
        return round in self._rounds

    def is_idle(self, node: str, round: int) -> bool:
        """True if ``node`` holds no local work in ``round``."""
        rs = self._rounds.get(round)
        return rs is None or node not in rs.active

    def active_nodes(self, round: int) -> frozenset[str]:
        """Nodes currently awake in ``round``."""
        rs = self._rounds.get(round)
        return frozenset() if rs is None else frozenset(rs.active)

    def outstanding(self, round: int) -> tuple[str, ...]:
        """Ids of messages in ``round`` with sent-but-unacknowledged copies."""
        rs = self._rounds.get(round)
        if rs is None:
            return ()
        return tuple(
            sorted(
                msg_id
                for msg_id, st in rs.messages.items()
                if st.sent - st.acked
            )
        )

    def is_quiescent(self, round: int) -> bool:
        """True if every node is idle and no work is unreturned in ``round``."""
        rs = self._rounds.get(round)
        if rs is None:
            return True
        if rs.active:
            return False
        return all(not (st.sent - st.acked) for st in rs.messages.values())

    def outstanding_chains(self, round: int) -> list[tuple[str, ...]]:
        """Causal chains (root-first message ids) of unreturned work."""
        rs = self._rounds.get(round)
        if rs is None:
            return []
        chains = []
        for msg_id in self.outstanding(round):
            chain = [msg_id]
            parent = rs.messages[msg_id].parent
            while parent is not None:
                chain.append(parent)
                parent = rs.messages[parent].parent
            chain.reverse()
            chains.append(tuple(chain))
        return chains


# ---------------------------------------------------------------------------
# Trace checking
# ---------------------------------------------------------------------------


def first_quiescence_event(
    participants: Iterable[str],
    initiator: str,
    events: Sequence[Event],
    round: int,
) -> tuple[int, Event] | None:
    """First event after which ``round`` is quiescent, or ``None``.

    The scan is incremental: the decision at each index uses only the
    events observed up to that index, never future deliveries.  A round is
    only considered once at least one event touching it has been observed;
    before that no promise about it is meaningful.
    """
    detector = QuiescenceDetector(participants, initiator)
    for index, event in enumerate(events):
        detector.apply(event)
        if detector.has_activity(round) and detector.is_quiescent(round):
            return index, event
    return None


@dataclass
class TraceReport:
    """Result of checking one concrete trace."""

    ok: bool
    errors: list[str]
    #: round -> (index, event) of first quiescence, or None if never reached
    first_quiescence: dict[int, tuple[int, Event] | None]
    #: round -> causal chains of work still unreturned at end of trace
    outstanding_chains: dict[int, list[tuple[str, ...]]]
    #: round -> nodes still awake at end of trace
    active_nodes: dict[int, frozenset[str]]
    #: round -> quiescent at end of trace
    quiescent: dict[int, bool]


def check_trace(
    participants: Iterable[str],
    initiator: str,
    events: Sequence[Event],
    rounds: Iterable[int] | None = None,
) -> TraceReport:
    """Check a concrete trace and report per-round quiescence.

    Illegal events are collected in ``errors`` (and skipped) instead of
    aborting the scan, so a single report describes the whole trace.
    """
    detector = QuiescenceDetector(participants, initiator)
    if rounds is None:
        rounds = sorted(
            {ev.round for ev in events if isinstance(ev, (Send, Idle))}
        )
    rounds = list(rounds)
    errors: list[str] = []
    first: dict[int, tuple[int, Event]] = {}
    for index, event in enumerate(events):
        try:
            detector.apply(event)
        except TraceError as exc:
            errors.append(f"event {index} ({event!r}): {exc}")
            continue
        for r in rounds:
            if (
                r not in first
                and detector.has_activity(r)
                and detector.is_quiescent(r)
            ):
                first[r] = (index, event)
    return TraceReport(
        ok=not errors,
        errors=errors,
        first_quiescence={r: first.get(r) for r in rounds},
        outstanding_chains={r: detector.outstanding_chains(r) for r in rounds},
        active_nodes={r: detector.active_nodes(r) for r in rounds},
        quiescent={r: detector.is_quiescent(r) for r in rounds},
    )


# ---------------------------------------------------------------------------
# Partial-order enumeration
# ---------------------------------------------------------------------------


def enumerate_delivery_orders(
    messages: Iterable[Hashable],
    dependencies: Iterable[tuple[Hashable, Hashable]] = (),
) -> list[tuple[Hashable, ...]]:
    """Enumerate every legal delivery order of a small partial order.

    ``dependencies`` holds ``(before, after)`` pairs: ``before`` must be
    delivered before ``after`` (e.g. a parent before its derived child).
    At most :data:`MAX_ENUMERATED_MESSAGES` messages are accepted.  Returns
    every linear extension as a tuple, in deterministic order.
    """
    msgs = list(messages)
    if len(msgs) > MAX_ENUMERATED_MESSAGES:
        raise ValueError(
            f"at most {MAX_ENUMERATED_MESSAGES} work messages can be "
            f"enumerated, got {len(msgs)}"
        )
    if len(set(msgs)) != len(msgs):
        raise ValueError("duplicate message id in enumeration input")
    known = set(msgs)
    preds: dict[Hashable, set[Hashable]] = {m: set() for m in msgs}
    for before, after in dependencies:
        if before not in known or after not in known:
            raise ValueError(
                f"dependency references unknown message: "
                f"{before!r} -> {after!r}"
            )
        if before == after:
            raise ValueError(f"self dependency on {before!r}")
        preds[after].add(before)

    orders: list[tuple[Hashable, ...]] = []
    placed: set[Hashable] = set()
    current: list[Hashable] = []

    def backtrack() -> None:
        if len(current) == len(msgs):
            orders.append(tuple(current))
            return
        for m in msgs:
            if m in placed or not preds[m] <= placed:
                continue
            placed.add(m)
            current.append(m)
            backtrack()
            current.pop()
            placed.discard(m)

    backtrack()
    if msgs and not orders:
        raise ValueError(
            "dependencies contain a cycle; no legal delivery order exists"
        )
    return orders


def parent_dependencies(
    pairs: Iterable[tuple[Hashable, Hashable | None]],
) -> list[tuple[Hashable, Hashable]]:
    """Build ``(parent, child)`` dependencies from ``(msg_id, parent)`` pairs."""
    return [(parent, msg_id) for msg_id, parent in pairs if parent is not None]
