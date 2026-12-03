"""Gate-addressed message envelopes and an in-memory transport mailbox.

Every multiplication gate produces exactly three result-share messages, one
per node.  Messages are addressed by ``(circuit_id, gate_id, round)`` and carry
a globally stable ``message_id`` so that a transport which repeats delivery
(at-least-once semantics) can be de-duplicated by the receiving node.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Envelope:
    """One result-share message sent by node ``sender`` to node ``recipient``."""

    message_id: str
    circuit_id: str
    gate_id: str
    round: int
    sender: int
    recipient: int
    wire_id: str
    value: int

    @property
    def gate_key(self) -> Tuple[str, str, int]:
        return (self.circuit_id, self.gate_id, self.round)


class Mailbox:
    """In-memory ordered queues plus a permanent record of posted envelopes.

    The queues model the live transport; :attr:`sent` keeps every envelope ever
    posted so that a gate's messages can be re-delivered repeatedly by gate
    number (simulating redelivery / retries).  Receiving nodes are responsible
    for idempotent de-duplication via :meth:`Party.receive`.
    """

    def __init__(self, node_count: int = 3) -> None:
        self.node_count = node_count
        self._queues: Dict[int, List[Envelope]] = {i: [] for i in range(node_count)}
        self.sent: List[Envelope] = []
        #: Number of times each envelope was handed to a node (including dups).
        self.delivery_attempts: int = 0

    def post(self, envelope: Envelope) -> None:
        if envelope.recipient not in self._queues:
            raise ValueError(f"unknown recipient node {envelope.recipient}")
        self._queues[envelope.recipient].append(envelope)
        self.sent.append(envelope)

    def pending(self, recipient: Optional[int] = None) -> List[Envelope]:
        """Return queued envelopes without removing them."""
        if recipient is None:
            return [env for q in self._queues.values() for env in q]
        return list(self._queues[recipient])

    def pop(self, recipient: int) -> List[Envelope]:
        """Remove and return all queued envelopes for ``recipient``."""
        queue = self._queues[recipient]
        out = list(queue)
        queue.clear()
        return out

    def record_delivery_attempt(self, count: int = 1) -> None:
        self.delivery_attempts += count

    def gate_envelopes(
        self, circuit_id: str, gate_id: str, round: int = 0
    ) -> List[Envelope]:
        """All posted envelopes belonging to one gate run (by gate number)."""
        return [
            env
            for env in self.sent
            if env.circuit_id == circuit_id
            and env.gate_id == gate_id
            and env.round == round
        ]

    def redelivery_copies(
        self, circuit_id: str, gate_id: str, round: int = 0, times: int = 1
    ) -> List[Envelope]:
        """Return ``times`` copies of each gate envelope for re-delivery.

        The envelopes themselves are immutable and reused; the receiver's
        message-id de-duplication makes repeated delivery harmless.
        """
        base = self.gate_envelopes(circuit_id, gate_id, round)
        if times < 1:
            raise ValueError("times must be >= 1")
        return base * times
