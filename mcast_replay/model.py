"""Data model for the source-tree multicast routing replay bench.

The bench replays a source-based multicast distribution tree (SSM style).
State is kept independently per ``(source, group)`` pair even when several
sources share the same group address.

The model is deliberately small and explicit so that every ordering of
same-timestamp events can be replayed deterministically:

* :class:`Topology` describes bench router ports and the (possibly shared)
  layer-2 segments they attach to.
* :class:`GroupState` holds the current reverse-path upstream ingress, the
  per-segment downstream state (listeners, interested/pruning peers, the
  pending prune-override timer and the committed-prune flag) and the
  sequenced graft request table.
* :class:`Trace` collects the replay output: ``forward`` records for every
  port a data packet is actually forwarded out of, ``control`` records for
  every protocol message observed or generated, and ``drop`` /
  ``observation`` records for the decisions in between.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# Protocol / event vocabulary
# ---------------------------------------------------------------------------

class MsgKind:
    """Control-message kinds understood by the replay."""

    JOIN = "join"
    LEAVE = "leave"
    PRUNE = "prune"
    PRUNE_OVERRIDE = "prune_override"
    GRAFT = "graft"
    GRAFT_ACK = "graft_ack"

    ALL = (
        JOIN,
        LEAVE,
        PRUNE,
        PRUNE_OVERRIDE,
        GRAFT,
        GRAFT_ACK,
    )


class EventType:
    """Input event kinds accepted by :meth:`ReplayBench.step`."""

    SET_UPSTREAM = "set_upstream"
    UPSTREAM_CHANGE = "upstream_change"
    ADD_LISTENER = "add_listener"
    REMOVE_LISTENER = "remove_listener"
    MESSAGE = "message"
    DATA = "data"
    FIRE_TIMER = "fire_timer"

    # Convenience aliases so scripts can use the protocol vocabulary.
    JOIN = "join"
    LEAVE = "leave"

    ALIASES = {
        "join": ADD_LISTENER,
        "leave": REMOVE_LISTENER,
    }


class TraceKind:
    FORWARD = "forward"
    CONTROL = "control"
    DROP = "drop"
    OBSERVATION = "observation"


class PruneStatus:
    NONE = "none"
    PENDING_OVERRIDE = "pending_override"
    PRUNED = "pruned"


class UpstreamPhase:
    NONE = "none"            # no upstream subscription request sent yet
    JOINED = "joined"        # Join sent on the current upstream
    PRUNED = "pruned"        # upstream Prune sent, branch cut
    GRAFTED = "grafted"      # sequenced Graft sent on current upstream


class ScenarioError(ValueError):
    """Raised when a replay scenario is malformed or references unknown state."""


def override_timer_id(source: str, group: str, segment: str) -> str:
    """Deterministic id of the prune-override timer for one (S,G,segment)."""
    return f"ov:{source}|{group}|{segment}"


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PortSpec:
    """A port (interface) owned by the bench router."""

    id: str
    segment: str
    router: str = "R"


@dataclass(frozen=True)
class SegmentSpec:
    """A layer-2 segment.

    ``role="downstream"`` (default) marks segments on which the bench
    forwards multicast traffic to receivers / downstream routers.
    ``role="upstream"`` marks reverse-path segments toward the source; the
    bench never forwards data back out of an upstream segment (the RPF
    ingress itself is excluded from the egress list).

    ``shared=True`` marks a multi-access segment (e.g. Ethernet) where a
    Prune from one router must wait for the prune-override interval before
    taking effect. ``shared=False`` is a point-to-point link where a Prune
    takes effect immediately.

    ``port`` is the bench router's own attachment port on the segment;
    ``peers`` lists the neighbouring routers reachable on the segment.
    """

    id: str
    port: str
    shared: bool = True
    peers: tuple[str, ...] = ()
    role: str = "downstream"


class Topology:
    """Ports and segments of the replayed bench router."""

    def __init__(
        self,
        ports: Iterable[PortSpec | dict[str, Any]] = (),
        segments: Iterable[SegmentSpec | dict[str, Any]] = (),
    ) -> None:
        self.ports: dict[str, PortSpec] = {}
        for p in ports:
            spec = p if isinstance(p, PortSpec) else PortSpec(**p)
            if spec.id in self.ports:
                raise ScenarioError(f"duplicate port id: {spec.id}")
            self.ports[spec.id] = spec

        self.segments: dict[str, SegmentSpec] = {}
        for s in segments:
            spec = s if isinstance(s, SegmentSpec) else SegmentSpec(**s)
            if spec.id in self.segments:
                raise ScenarioError(f"duplicate segment id: {spec.id}")
            self.segments[spec.id] = spec

        self._validate()

    def _validate(self) -> None:
        for seg in self.segments.values():
            if seg.port not in self.ports:
                raise ScenarioError(
                    f"segment {seg.id!r} references unknown port {seg.port!r}"
                )
            if self.ports[seg.port].segment != seg.id:
                raise ScenarioError(
                    f"segment {seg.id!r} owns port {seg.port!r} but that port "
                    f"is attached to segment {self.ports[seg.port].segment!r}"
                )
        for port in self.ports.values():
            if port.segment not in self.segments:
                raise ScenarioError(
                    f"port {port.id!r} references unknown segment {port.segment!r}"
                )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Topology":
        return cls(
            ports=data.get("ports", []),
            segments=data.get("segments", []),
        )

    def require_port(self, port_id: str) -> PortSpec:
        try:
            return self.ports[port_id]
        except KeyError as exc:
            raise ScenarioError(f"unknown port {port_id!r}") from exc

    def require_segment(self, segment_id: str) -> SegmentSpec:
        try:
            return self.segments[segment_id]
        except KeyError as exc:
            raise ScenarioError(f"unknown segment {segment_id!r}") from exc


# ---------------------------------------------------------------------------
# Per-(source, group) runtime state
# ---------------------------------------------------------------------------

@dataclass
class TimerRecord:
    """A scheduled timer (the replay fires it through a ``fire_timer`` event)."""

    id: str
    due_at: float
    kind: str
    source: str
    group: str
    segment: str
    prune_from: str | None = None
    epoch: int = 0
    canceled: bool = False
    fired: bool = False


@dataclass
class GraftRequest:
    """One sequenced Graft outstanding to a specific upstream neighbour."""

    seq: int
    neighbor: str
    port: str
    sent_at: float
    generation: int
    acked: bool = False


@dataclass
class UpstreamState:
    """Current reverse-path ingress and graft/ack bookkeeping for one (S,G)."""

    port: str | None = None
    neighbor: str | None = None
    generation: int = 0
    phase: str = UpstreamPhase.NONE
    seq_next: int = 0
    grafts: dict[int, GraftRequest] = field(default_factory=dict)
    active_seq: int | None = None
    confirmed_seq: int | None = None

    def pending_seqs(self) -> list[int]:
        return [seq for seq, req in self.grafts.items() if not req.acked]


@dataclass
class SegmentState:
    """Downstream state of one shared (or point-to-point) segment for (S,G)."""

    segment_id: str
    listeners: set[str] = field(default_factory=set)
    interested_peers: set[str] = field(default_factory=set)
    pruned_peers: set[str] = field(default_factory=set)
    status: str = PruneStatus.NONE
    prune_timer_id: str | None = None
    prune_due: float | None = None
    prune_from: str | None = None
    arm_count: int = 0
    prune_epoch: int = 0

    @property
    def has_interest(self) -> bool:
        return bool(self.listeners or self.interested_peers)

    @property
    def override_pending(self) -> bool:
        return self.status == PruneStatus.PENDING_OVERRIDE

    def forwarding_eligible(self) -> bool:
        """Whether a data packet may be sent onto this segment.

        A committed prune blocks forwarding. During the prune-override
        window the prune is only pending, so forwarding continues (the
        action is revoked if an override / new membership arrives first).
        """
        if self.status == PruneStatus.PRUNED:
            return False
        return self.has_interest or self.override_pending


@dataclass
class GroupState:
    """All replay state for one ``(source, group)`` pair."""

    source: str
    group: str
    upstream: UpstreamState = field(default_factory=UpstreamState)
    segments: dict[str, SegmentState] = field(default_factory=dict)

    def segment(self, segment_id: str) -> SegmentState:
        try:
            return self.segments[segment_id]
        except KeyError as exc:
            raise ScenarioError(
                f"no segment state {segment_id!r} for "
                f"({self.source}, {self.group})"
            ) from exc

    def has_downstream_interest(self) -> bool:
        return any(seg.forwarding_eligible() for seg in self.segments.values())


# ---------------------------------------------------------------------------
# Trace output
# ---------------------------------------------------------------------------

class Trace:
    """Ordered replay output. Every record is a JSON-safe dict."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def add(self, kind: str, **fields: Any) -> dict[str, Any]:
        record = {"index": len(self.records), "kind": kind, **fields}
        self.records.append(record)
        return record

    def _by_kind(self, kind: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r["kind"] == kind]

    @property
    def forwards(self) -> list[dict[str, Any]]:
        """Every actual data forward: one record per egress port."""
        return self._by_kind(TraceKind.FORWARD)

    @property
    def controls(self) -> list[dict[str, Any]]:
        """All control messages, including ``dir='in'`` observed messages."""
        return self._by_kind(TraceKind.CONTROL)

    @property
    def outgoing_controls(self) -> list[dict[str, Any]]:
        return [r for r in self.controls if r.get("dir") == "out"]

    @property
    def drops(self) -> list[dict[str, Any]]:
        return self._by_kind(TraceKind.DROP)

    @property
    def observations(self) -> list[dict[str, Any]]:
        return self._by_kind(TraceKind.OBSERVATION)

    def of_kind(self, **fields: Any) -> list[dict[str, Any]]:
        out = []
        for rec in self.records:
            if all(rec.get(k) == v for k, v in fields.items()):
                out.append(rec)
        return out

    def to_jsonl(self) -> str:
        import json

        return "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True)
                         for r in self.records)

    def to_text(self) -> str:
        lines: list[str] = []
        for r in self.records:
            t = r.get("t", 0)
            kind = r["kind"].upper()
            if r["kind"] == TraceKind.FORWARD:
                lines.append(
                    f"[t={t}] FORWARD pkt={r.get('packet')} "
                    f"({r.get('source')},{r.get('group')}) "
                    f"ingress={r.get('ingress')} egress={r.get('egress')} "
                    f"segment={r.get('segment')}"
                )
            elif r["kind"] == TraceKind.CONTROL:
                arrow = "->" if r.get("dir") == "out" else "<-"
                target = r.get("to") or r.get("from") or ""
                seq = f" seq={r['seq']}" if r.get("seq") is not None else ""
                lines.append(
                    f"[t={t}] CONTROL {r.get('dir')} {r.get('msg')} "
                    f"({r.get('source')},{r.get('group')}) "
                    f"port={r.get('port')} {arrow} {target}{seq}"
                )
            elif r["kind"] == TraceKind.DROP:
                lines.append(
                    f"[t={t}] DROP pkt={r.get('packet')} "
                    f"({r.get('source')},{r.get('group')}) "
                    f"port={r.get('port')} reason={r.get('reason')} "
                    f"detail={r.get('detail', '')}"
                )
            else:
                action = r.get("action", "observation")
                skip = {"index", "kind", "t", "action"}
                kv = " ".join(
                    f"{k}={_fmt_value(v)}" for k, v in r.items()
                    if k not in skip
                )
                lines.append(f"[t={t}] OBS {action} {kv}".rstrip())
        return "\n".join(lines)


def _fmt_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return "[" + ",".join(str(v) for v in sorted(value, key=str)) + "]"
    if value is None:
        return "-"
    return str(value)


@dataclass
class ReplayResult:
    bench: "ReplayBench"  # forward reference; concrete class in engine
    trace: Trace
    scenario: dict[str, Any] = field(default_factory=dict)
