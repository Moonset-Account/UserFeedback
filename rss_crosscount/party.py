"""A single RSS node (one of the three machines).

Node ``i`` always holds the adjacent share pair ``(s_i, s_{i+1})`` of every
wire it participates in (indices mod 3).  For a multiplication gate it:

1. covers the three product terms derivable from its adjacent pair;
2. adds the mask shared with the next node (``r_i``);
3. subtracts the mask shared with the previous node (``r_{i-1}``);
4. keeps its own result share ``z_i`` and receives ``z_{i+1}`` from the next
   node (which sends its result share to its previous node, i.e. to ``i``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .field import PrimeField
from .mailbox import Envelope

WireKey = Tuple[str, str]


class ProtocolError(RuntimeError):
    """Raised when a protocol message or wire state violates the RSS rules."""


@dataclass
class Party:
    """State of one of the three replicated-secret-sharing nodes."""

    party_id: int
    field: PrimeField

    #: wire key ``(circuit_id, wire_id)`` -> ``[own_share_i, next_share_{i+1}]``
    wires: Dict[WireKey, List[Optional[int]]] = field(default_factory=dict)

    #: Message ids already applied (idempotent receipt under redelivery).
    seen_messages: set = field(default_factory=set)
    #: Every envelope handed to this node, including duplicate deliveries.
    inbox: List[Envelope] = field(default_factory=list)
    duplicate_count: int = 0
    applied_count: int = 0

    #: Observability log of pairwise masks used: (gate key, r_next, r_prev).
    mask_usage: List[Dict[str, Any]] = field(default_factory=list)

    # -- wire storage -----------------------------------------------------
    def store_input_pair(
        self, circuit_id: str, wire_id: str, pair: Tuple[int, int]
    ) -> None:
        key = (circuit_id, wire_id)
        if key in self.wires:
            raise ProtocolError(
                f"node {self.party_id}: wire {key} already has shares"
            )
        self.wires[key] = [self.field.reduce(pair[0]), self.field.reduce(pair[1])]

    def pair(self, circuit_id: str, wire_id: str) -> Tuple[int, int]:
        try:
            slot = self.wires[(circuit_id, wire_id)]
        except KeyError as exc:
            raise ProtocolError(
                f"node {self.party_id}: unknown wire {(circuit_id, wire_id)}"
            ) from exc
        if slot[0] is None or slot[1] is None:
            raise ProtocolError(
                f"node {self.party_id}: wire {(circuit_id, wire_id)} is incomplete"
            )
        return slot[0], slot[1]  # type: ignore[return-value]

    def own_share(self, circuit_id: str, wire_id: str) -> int:
        """This node's own additive share ``s_i`` (first component of pair)."""
        slot = self.wires[(circuit_id, wire_id)]
        if slot[0] is None:
            raise ProtocolError(
                f"node {self.party_id}: own share of {(circuit_id, wire_id)} missing"
            )
        return slot[0]

    def install_output_own_share(
        self, circuit_id: str, wire_id: str, own_z: int
    ) -> None:
        """Install this node's locally computed result share ``z_i``."""
        key = (circuit_id, wire_id)
        existing = self.wires.get(key)
        if existing is not None and existing[0] is not None:
            raise ProtocolError(
                f"node {self.party_id}: output wire {key} already computed"
            )
        self.wires[key] = [self.field.reduce(own_z), None]

    # -- multiplication local computation ---------------------------------
    def multiplication_terms(
        self, circuit_id: str, left: str, right: str
    ) -> int:
        """Sum the three product terms covered by this node's adjacent pair.

        With held pairs ``(x_i, x_{i+1})`` and ``(y_i, y_{i+1})`` the three
        terms are::

            x_i*y_i + x_i*y_{i+1} + x_{i+1}*y_i

        Across the three nodes these nine terms cover every product of the two
        triples exactly once, so their sum is ``x * y``.
        """
        xi, xi1 = self.pair(circuit_id, left)
        yi, yi1 = self.pair(circuit_id, right)
        p = self.field.p
        return (xi * yi + xi * yi1 + xi1 * yi) % p

    def compute_result_share(
        self,
        circuit_id: str,
        gate_key: Tuple[str, str, int],
        left: str,
        right: str,
        r_next: int,
        r_prev: int,
    ) -> int:
        """Compute ``z_i = T_i + r_i - r_{i-1}`` (mod p).

        ``r_next`` is the random mask shared with node ``i+1`` (added);
        ``r_prev`` is the mask shared with node ``i-1`` (subtracted).
        """
        r_next = self.field.reduce(r_next)
        r_prev = self.field.reduce(r_prev)
        t = self.multiplication_terms(circuit_id, left, right)
        z = (t + r_next - r_prev) % self.field.p
        self.mask_usage.append(
            {
                "node": self.party_id,
                "gate_key": gate_key,
                "r_next": r_next,
                "r_prev": r_prev,
            }
        )
        return z

    # -- message receipt ----------------------------------------------------
    def receive(self, envelope: Envelope) -> bool:
        """Apply a result-share envelope.

        Returns ``True`` if the envelope was applied for the first time and
        ``False`` if it was a repeated delivery of an already seen message.
        Repeated deliveries are counted but never change state.
        """
        self.inbox.append(envelope)
        expected_sender = (self.party_id + 1) % 3
        if envelope.recipient != self.party_id:
            raise ProtocolError(
                f"node {self.party_id}: envelope {envelope.message_id} is "
                f"addressed to node {envelope.recipient}"
            )
        if envelope.sender != expected_sender:
            raise ProtocolError(
                f"node {self.party_id}: expected message from node "
                f"{expected_sender}, got sender {envelope.sender} "
                f"({envelope.message_id})"
            )

        if envelope.message_id in self.seen_messages:
            self.duplicate_count += 1
            return False

        self.seen_messages.add(envelope.message_id)
        self.applied_count += 1

        key = (envelope.circuit_id, envelope.wire_id)
        slot = self.wires.get(key)
        if slot is None:
            # The local own share should have been installed first; create a
            # slot defensively so an out-of-order transport cannot lose data.
            slot = [None, None]
            self.wires[key] = slot
        slot[1] = self.field.reduce(envelope.value)
        return True

    def output_pair_ready(self, circuit_id: str, wire_id: str) -> bool:
        slot = self.wires.get((circuit_id, wire_id))
        return slot is not None and slot[0] is not None and slot[1] is not None
