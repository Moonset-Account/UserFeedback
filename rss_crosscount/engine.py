"""Three-party replicated secret sharing calculator.

``RSSCalculator`` simulates the three nodes in one process while keeping their
states strictly separated (each :class:`~rss_crosscount.party.Party` only sees
its own adjacent pairs and its own messages).  It provides:

* :meth:`RSSCalculator.add_input` -- split one input into ``(a, b, c)`` and
  distribute adjacent pairs to P0/P1/P2;
* :meth:`RSSCalculator.add` -- local addition gate (no communication);
* :meth:`RSSCalculator.prepare_mul` / :meth:`RSSCalculator.deliver_gate` /
  :meth:`RSSCalculator.mul` -- the masked three-term multiplication protocol
  with gate-addressed, idempotent, repeatable delivery;
* :meth:`RSSCalculator.accept` / :meth:`RSSCalculator.output_report` -- the
  acceptance party reconstructs a total from the three output shares.

Multiple logical circuits live in independent namespaces keyed by
``circuit_id``; gates are keyed by ``(circuit_id, gate_id, round)`` and mask
randomness is drawn fresh for every such gate run.
"""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .field import PrimeField
from .mailbox import Envelope, Mailbox
from .party import Party, ProtocolError
from .sharing import ShareTriple, reconstruct_shares, split_secret

NODE_COUNT = 3


@dataclass(frozen=True)
class GateRun:
    """Record of one executed multiplication gate run."""

    circuit_id: str
    gate_id: str
    round: int
    output_wire: str
    masks: Tuple[int, int, int]
    envelopes: Tuple[Envelope, ...]

    @property
    def key(self) -> Tuple[str, str, int]:
        return (self.circuit_id, self.gate_id, self.round)


@dataclass
class Circuit:
    """A named logical circuit with its own wire/gate namespace."""

    circuit_id: str
    wires: set = field(default_factory=set)


@dataclass(frozen=True)
class OutputReport:
    """The three output shares handed to the acceptance/analysis side.

    The analyzer only ever sees this report (or the raw ``shares`` tuple); it
    can reconstruct the field total but has no access to node state.
    """

    circuit_id: str
    wire_id: str
    p: int
    shares: Tuple[int, int, int]

    @property
    def total(self) -> int:
        return reconstruct_shares(self.shares, self.p)


class Analyzer:
    """验收方 / analysis endpoint: reconstructs totals from output shares."""

    def __init__(self, p: int) -> None:
        self.field = PrimeField(p)

    def reconstruct(self, shares: Sequence[int]) -> int:
        return reconstruct_shares(shares, self.field.p)

    def from_report(self, report: OutputReport) -> int:
        return report.total


class RSSCalculator:
    """Coordinator + three node states for the replicated RSS calculator."""

    def __init__(
        self,
        p: int = 7,
        rng: Optional[Any] = None,
        *,
        seed: Optional[int] = 20261204,
    ) -> None:
        self.field = PrimeField(p)
        self.p = p
        if rng is not None:
            self.rng = rng
        else:
            self.rng = random.Random(seed)
        self.parties: List[Party] = [
            Party(party_id=i, field=self.field) for i in range(NODE_COUNT)
        ]
        self.mailbox = Mailbox(NODE_COUNT)
        self.analyzer = Analyzer(p)
        self.circuits: Dict[str, Circuit] = {}
        #: Every gate run ever prepared, keyed by (circuit, gate, round).
        self.gate_runs: Dict[Tuple[str, str, int], GateRun] = {}
        #: Observability log of fresh masking draws per gate run.
        self.mask_log: List[Dict[str, Any]] = []
        self._circuit_seq = 0
        self._wire_seq = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Circuit / wire management
    # ------------------------------------------------------------------
    def create_circuit(self, circuit_id: Optional[str] = None) -> str:
        with self._lock:
            if circuit_id is None:
                self._circuit_seq += 1
                circuit_id = f"circuit-{self._circuit_seq}"
            if circuit_id in self.circuits:
                raise ProtocolError(f"circuit {circuit_id!r} already exists")
            self.circuits[circuit_id] = Circuit(circuit_id=circuit_id)
            return circuit_id

    def _require_circuit(self, circuit_id: str) -> Circuit:
        try:
            return self.circuits[circuit_id]
        except KeyError as exc:
            raise ProtocolError(f"unknown circuit {circuit_id!r}") from exc

    def _new_wire_id(self, prefix: str = "w") -> str:
        self._wire_seq += 1
        return f"{prefix}{self._wire_seq}"

    def _check_wire_free(self, circuit: Circuit, wire_id: str) -> None:
        if wire_id in circuit.wires:
            raise ProtocolError(
                f"wire {wire_id!r} already exists in circuit {circuit.circuit_id!r}"
            )

    # ------------------------------------------------------------------
    # Inputs and constants
    # ------------------------------------------------------------------
    def add_input(
        self, circuit_id: str, wire_id: str, value: int
    ) -> str:
        """Split ``value`` and distribute adjacent pairs to the three nodes.

        Returns the wire id.  Each node stores exactly its adjacent pair; the
        triple of own shares reconstructs ``value mod p``.
        """
        with self._lock:
            circuit = self._require_circuit(circuit_id)
            self._check_wire_free(circuit, wire_id)
            triple: ShareTriple = split_secret(self.field, value, self.rng)
            for node in range(NODE_COUNT):
                self.parties[node].store_input_pair(
                    circuit_id, wire_id, triple.node_pair(node)
                )
            circuit.wires.add(wire_id)
            return wire_id

    def add_constant(
        self, circuit_id: str, wire_id: str, value: int
    ) -> str:
        """Publish a public constant as shares ``(v, 0, 0)``.

        Constants are public, so no randomness is needed; the same adjacent-pair
        layout is used and the gate algebra works unchanged.
        """
        with self._lock:
            circuit = self._require_circuit(circuit_id)
            self._check_wire_free(circuit, wire_id)
            v = self.field.reduce(value)
            triple = ShareTriple(v, 0, 0)
            for node in range(NODE_COUNT):
                self.parties[node].store_input_pair(
                    circuit_id, wire_id, triple.node_pair(node)
                )
            circuit.wires.add(wire_id)
            return wire_id

    # ------------------------------------------------------------------
    # Addition gate (local only)
    # ------------------------------------------------------------------
    def add(
        self,
        circuit_id: str,
        gate_id: str,
        left: str,
        right: str,
        *,
        output_wire: Optional[str] = None,
    ) -> str:
        """Evaluate ``out = left + right`` locally at every node.

        No communication is required: each node adds the two components of its
        adjacent pairs component-wise, producing the same replicated layout for
        the sum.  ``gate_id`` is recorded for gate-numbered traceability; the
        output wire defaults to ``gate_id``.
        """
        with self._lock:
            circuit = self._require_circuit(circuit_id)
            out = output_wire or gate_id
            self._check_wire_free(circuit, out)
            for party in self.parties:
                li0, li1 = party.pair(circuit_id, left)
                ri0, ri1 = party.pair(circuit_id, right)
                party.wires[(circuit_id, out)] = [
                    self.field.add(li0, ri0),
                    self.field.add(li1, ri1),
                ]
            circuit.wires.add(out)
            return out

    # ------------------------------------------------------------------
    # Multiplication gate (masked three-term RSS protocol)
    # ------------------------------------------------------------------
    def prepare_mul(
        self,
        circuit_id: str,
        gate_id: str,
        left: str,
        right: str,
        *,
        round: int = 0,
        output_wire: Optional[str] = None,
    ) -> GateRun:
        """Run the local phase of one multiplication gate.

        Fresh independent masks ``(r0, r1, r2)`` are drawn for this
        ``(circuit_id, gate_id, round)`` run.  Node ``i`` computes

        ``z_i = T_i + r_i - r_{i-1}``

        with ``T_i`` the three product terms covered by its adjacent pair,
        installs ``z_i`` as its own output share, and creates the envelope it
        sends to the previous node ``i-1``.  Envelopes are posted to the
        mailbox but not delivered here; use :meth:`deliver_gate` or
        :meth:`deliver_pending`.
        """
        with self._lock:
            circuit = self._require_circuit(circuit_id)
            key = (circuit_id, gate_id, round)
            if key in self.gate_runs:
                raise ProtocolError(
                    f"gate run {key} already prepared; redeliver its messages "
                    "instead of re-executing the gate"
                )
            out = output_wire or gate_id
            self._check_wire_free(circuit, out)
            # Touch operands early so unknown wires fail before drawing masks.
            for party in self.parties:
                party.pair(circuit_id, left)
                party.pair(circuit_id, right)

            masks = tuple(self.field.rand(self.rng) for _ in range(NODE_COUNT))
            self.mask_log.append(
                {
                    "circuit_id": circuit_id,
                    "gate_id": gate_id,
                    "round": round,
                    "masks": masks,
                }
            )

            envelopes: List[Envelope] = []
            for i, party in enumerate(self.parties):
                r_next = masks[i]          # shared with node (i+1)
                r_prev = masks[(i - 1) % NODE_COUNT]  # shared with node (i-1)
                z_i = party.compute_result_share(
                    circuit_id, key, left, right, r_next, r_prev
                )
                party.install_output_own_share(circuit_id, out, z_i)
                recipient = (i - 1) % NODE_COUNT
                env = Envelope(
                    message_id=f"{circuit_id}|{gate_id}|r{round}|s{i}",
                    circuit_id=circuit_id,
                    gate_id=gate_id,
                    round=round,
                    sender=i,
                    recipient=recipient,
                    wire_id=out,
                    value=z_i,
                )
                envelopes.append(env)
                self.mailbox.post(env)

            run = GateRun(
                circuit_id=circuit_id,
                gate_id=gate_id,
                round=round,
                output_wire=out,
                masks=masks,
                envelopes=tuple(envelopes),
            )
            self.gate_runs[key] = run
            circuit.wires.add(out)
            return run

    def deliver_gate(
        self,
        circuit_id: str,
        gate_id: str,
        round: int = 0,
        *,
        repeats: int = 1,
    ) -> int:
        """Deliver the gate's three envelopes by gate number.

        ``repeats`` re-hands every envelope to its recipient that many times
        (the first delivery is the normal one; extra copies simulate repeated
        delivery).  Node-side de-duplication keeps the output unchanged.
        Returns the number of envelope hand-offs attempted.
        """
        if repeats < 1:
            raise ValueError("repeats must be >= 1")
        with self._lock:
            key = (circuit_id, gate_id, round)
            try:
                run = self.gate_runs[key]
            except KeyError as exc:
                raise ProtocolError(f"no prepared gate run for {key}") from exc
            attempts = 0
            for _ in range(repeats):
                for env in run.envelopes:
                    self.parties[env.recipient].receive(env)
                    attempts += 1
            self.mailbox.record_delivery_attempt(attempts)
            return attempts

    def redeliver_gate(
        self, circuit_id: str, gate_id: str, round: int = 0, *, times: int = 1
    ) -> int:
        """Re-deliver a previously prepared gate's messages ``times`` rounds."""
        if times < 1:
            raise ValueError("times must be >= 1")
        return self.deliver_gate(circuit_id, gate_id, round, repeats=times)

    def deliver_pending(self) -> int:
        """Deliver all envelopes currently queued in the mailbox once.

        Returns the number of envelopes drained.  Queued envelopes that were
        already applied via :meth:`deliver_gate` are de-duplicated by the
        receiving nodes.
        """
        with self._lock:
            drained = 0
            for node in range(NODE_COUNT):
                for env in self.mailbox.pop(node):
                    self.parties[node].receive(env)
                    drained += 1
            self.mailbox.record_delivery_attempt(drained)
            return drained

    def mul(
        self,
        circuit_id: str,
        gate_id: str,
        left: str,
        right: str,
        *,
        round: int = 0,
        output_wire: Optional[str] = None,
    ) -> str:
        """Convenience: prepare and immediately deliver one multiplication.

        Returns the output wire id.  For delivery-schedule / redelivery tests
        use :meth:`prepare_mul` followed by :meth:`deliver_gate`.
        """
        with self._lock:
            run = self.prepare_mul(
                circuit_id,
                gate_id,
                left,
                right,
                round=round,
                output_wire=output_wire,
            )
            self.deliver_gate(circuit_id, gate_id, round)
            return run.output_wire

    # ------------------------------------------------------------------
    # Acceptance / reconstruction
    # ------------------------------------------------------------------
    def output_shares(self, circuit_id: str, wire_id: str) -> Tuple[int, int, int]:
        """Return the three own result shares ``(z0, z1, z2)`` of a wire."""
        with self._lock:
            self._require_circuit(circuit_id)
            return tuple(
                self.parties[i].own_share(circuit_id, wire_id)
                for i in range(NODE_COUNT)
            )  # type: ignore[return-value]

    def output_report(self, circuit_id: str, wire_id: str) -> OutputReport:
        """Produce the report handed to the acceptance/analysis side."""
        return OutputReport(
            circuit_id=circuit_id,
            wire_id=wire_id,
            p=self.p,
            shares=self.output_shares(circuit_id, wire_id),
        )

    def accept(self, circuit_id: str, wire_id: str) -> int:
        """Reconstruct the field total from the three output shares."""
        return self.analyzer.reconstruct(
            self.output_shares(circuit_id, wire_id)
        ) % self.p

    def all_outputs_ready(self, circuit_id: str, wire_id: str) -> bool:
        return all(
            party.output_pair_ready(circuit_id, wire_id)
            for party in self.parties
        )
