"""Deterministic message bus with controllable ordering and link state.

Every send creates an immutable :class:`MessageEnvelope` with a monotonic
enqueue order and an optional ``delay`` in clock ticks.  Delivery is always
explicit (``deliver`` / ``pump``), so a test can hold a specific old
acknowledgement, drop a link, bring it back, and only then release the stale
message.

Messages whose underlying link is down stay pending and become deliverable
again when the link returns.  Cancelled envelopes (used when a conflict
quarantines a not-yet-flooded copy) are never delivered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .clock import ControlledClock
from .model import WirePayload


def _link_key(a: str, b: str) -> tuple[str, str]:
    return tuple(sorted((str(a), str(b))))  # type: ignore[return-value]


@dataclass
class MessageEnvelope:
    """One message travelling from ``src`` to ``dst``."""

    id: str
    src: str
    dst: str
    payload: WirePayload
    enqueue_seq: int
    born_tick: int
    deliver_at: int
    delivered: bool = False
    cancelled: bool = False
    delivered_tick: Optional[int] = None
    note: str = ""

    @property
    def link_key(self) -> tuple[str, str]:
        return _link_key(self.src, self.dst)

    def payload_kind(self) -> str:
        return type(self.payload).__name__


class MessageBus:
    """Global ordered queue plus per-link up/down state."""

    def __init__(self, clock: ControlledClock) -> None:
        self.clock = clock
        self._messages: dict[str, MessageEnvelope] = {}
        self._order: list[str] = []
        self._enqueue_counter = 0
        self._message_counter = 0
        #: link key -> up flag (links are undirected)
        self.link_up: dict[tuple[str, str], bool] = {}
        #: Optional hook invoked after a successful delivery (lab wires it).
        self.dispatcher: Optional[Callable[[MessageEnvelope], None]] = None

    # -- link state ---------------------------------------------------------

    def set_link(self, a: str, b: str, up: bool) -> None:
        self.link_up[_link_key(a, b)] = bool(up)

    def is_link_up(self, a: str, b: str) -> bool:
        return self.link_up.get(_link_key(a, b), False)

    def add_link(self, a: str, b: str) -> None:
        self.set_link(a, b, True)

    # -- sending ------------------------------------------------------------

    def send(
        self,
        src: str,
        dst: str,
        payload: WirePayload,
        *,
        delay: int = 0,
        note: str = "",
    ) -> MessageEnvelope:
        if delay < 0:
            raise ValueError("delay must be non-negative")
        self._message_counter += 1
        self._enqueue_counter += 1
        mid = f"m{self._message_counter}"
        now = self.clock.now
        env = MessageEnvelope(
            id=mid,
            src=str(src),
            dst=str(dst),
            payload=payload,
            enqueue_seq=self._enqueue_counter,
            born_tick=now,
            deliver_at=now + int(delay),
            note=note,
        )
        self._messages[mid] = env
        self._order.append(mid)
        return env

    def cancel(self, message_id: str) -> bool:
        env = self._messages.get(message_id)
        if env is None or env.delivered:
            return False
        env.cancelled = True
        return True

    # -- inspection ---------------------------------------------------------

    def get(self, message_id: str) -> MessageEnvelope:
        return self._messages[message_id]

    def all_messages(self) -> list[MessageEnvelope]:
        return [self._messages[mid] for mid in self._order]

    def pending(
        self,
        *,
        src: Optional[str] = None,
        dst: Optional[str] = None,
        payload_type: Optional[type] = None,
        include_blocked: bool = True,
    ) -> list[MessageEnvelope]:
        out: list[MessageEnvelope] = []
        for env in self.all_messages():
            if env.delivered or env.cancelled:
                continue
            if src is not None and env.src != src:
                continue
            if dst is not None and env.dst != dst:
                continue
            if payload_type is not None and not isinstance(env.payload, payload_type):
                continue
            if not include_blocked and not self.is_link_up(env.src, env.dst):
                continue
            out.append(env)
        return out

    def blocked_messages(self) -> list[MessageEnvelope]:
        """Pending messages whose link is currently down."""
        return [
            e
            for e in self.pending()
            if not self.is_link_up(e.src, e.dst)
        ]

    def due(self, now: Optional[int] = None) -> list[MessageEnvelope]:
        """Deliverable messages: due, not cancelled, link up, ordered.

        Ordering key is ``(deliver_at, enqueue_seq)`` — the controllable
        message order required by the experiment.
        """
        t = self.clock.now if now is None else now
        candidates = [
            e
            for e in self.pending()
            if e.deliver_at <= t and self.is_link_up(e.src, e.dst)
        ]
        candidates.sort(key=lambda e: (e.deliver_at, e.enqueue_seq))
        return candidates

    def find(
        self,
        *,
        src: Optional[str] = None,
        dst: Optional[str] = None,
        payload_type: Optional[type] = None,
        predicate: Optional[Callable[[MessageEnvelope], bool]] = None,
    ) -> Optional[MessageEnvelope]:
        for env in self.all_messages():
            if src is not None and env.src != src:
                continue
            if dst is not None and env.dst != dst:
                continue
            if payload_type is not None and not isinstance(env.payload, payload_type):
                continue
            if predicate is not None and not predicate(env):
                continue
            return env

    def find_all(
        self,
        *,
        src: Optional[str] = None,
        dst: Optional[str] = None,
        payload_type: Optional[type] = None,
        predicate: Optional[Callable[[MessageEnvelope], bool]] = None,
    ) -> list[MessageEnvelope]:
        out: list[MessageEnvelope] = []
        for env in self.all_messages():
            if src is not None and env.src != src:
                continue
            if dst is not None and env.dst != dst:
                continue
            if payload_type is not None and not isinstance(env.payload, payload_type):
                continue
            if predicate is not None and not predicate(env):
                continue
            out.append(env)
        return out

    # -- delivery -----------------------------------------------------------

    def deliver(self, message_id: str) -> MessageEnvelope:
        """Deliver one envelope immediately through the dispatcher.

        Link state and due time are intentionally bypassed here: scripts use
        this to release a precisely chosen old message.  Cancelled or already
        delivered envelopes are errors.
        """
        env = self._messages[message_id]
        if env.cancelled:
            raise RuntimeError(f"message {message_id} was cancelled")
        if env.delivered:
            raise RuntimeError(f"message {message_id} already delivered")
        env.delivered = True
        env.delivered_tick = self.clock.now
        if self.dispatcher is None:
            raise RuntimeError("bus.dispatcher is not wired")
        self.dispatcher(env)
        return env

    def pump(self, max_messages: Optional[int] = None) -> int:
        """Deliver due messages in deterministic order until idle or cap.

        Messages produced while delivering are included in the same pump round
        (depth-first-ish but still ordered by the global key).  Returns the
        number of envelopes delivered.
        """
        delivered = 0
        while max_messages is None or delivered < max_messages:
            due = self.due()
            if not due:
                break
            env = due[0]
            self.deliver(env.id)
            delivered += 1
        return delivered

    def summary(self) -> dict[str, Any]:
        return {
            "total": len(self._messages),
            "delivered": sum(1 for e in self._messages.values() if e.delivered),
            "pending": len(self.pending()),
            "blocked": len(self.blocked_messages()),
            "cancelled": sum(1 for e in self._messages.values() if e.cancelled),
        }
