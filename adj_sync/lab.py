"""Lab: wires the controlled clock and bus to :class:`SyncNode` instances and
provides the public snapshot/route view used by tests and the demo."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .bus import MessageBus, MessageEnvelope
from .clock import ControlledClock
from .model import (
    AckPayload,
    Advertisement,
    ClearRecord,
    ConflictRecord,
    Event,
    LsaMessage,
    LinkState,
    StreamKey,
    stream_key,
)
from .node import EdgeView, PendingItem, SyncNode
from .routing import RouteEdge, RouteTable, spf


@dataclass
class LinkSpec:
    a: str
    b: str
    metric: int = 1
    up: bool = True


@dataclass
class NodeSnapshot:
    """Per-node view returned by :meth:`Lab.snapshot`."""

    node: str
    adjacencies: dict[str, str]
    edges: list[EdgeView]
    lsdb: list[dict[str, object]]
    watermarks: dict[tuple[str, str], int]
    pending_sync: list[PendingItem]
    conflicts: list[ConflictRecord]
    stale_acks: list[Any]
    invalid_acks: list[Any]
    mismatched_acks: list[Any]
    ack_count: int
    event_count: int

    def edges_for_routing(self) -> list[RouteEdge]:
        return [
            RouteEdge(source=e.source, target=e.target, metric=e.metric)
            for e in self.edges
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": self.node,
            "adjacencies": dict(self.adjacencies),
            "edges": [
                {
                    "source": e.source,
                    "target": e.target,
                    "link_id": e.link_id,
                    "metric": e.metric,
                    "gen": e.gen,
                    "seq": e.seq,
                    "digest": e.digest,
                }
                for e in self.edges
            ],
            "lsdb": self.lsdb,
            "watermarks": {k if isinstance(k, str) else f"{k[0]}::{k[1]}": v
                            for k, v in self.watermarks.items()},
            "pending_sync": [
                {
                    "kind": p.kind,
                    "reason": p.reason,
                    "peer": p.peer,
                    "ref": p.ref,
                    "detail": p.detail,
                }
                for p in self.pending_sync
            ],
            "conflicts": [
                {
                    "key": f"{c.key[0]}::{c.key[1]}",
                    "gen": c.gen,
                    "seq": c.seq,
                    "first_digest": c.first_digest,
                    "second_digest": c.second_digest,
                }
                for c in self.conflicts
            ],
        }


class Lab:
    """Deterministic experiment harness."""

    def __init__(self, clock: Optional[ControlledClock] = None) -> None:
        self.clock = clock or ControlledClock()
        self.bus = MessageBus(self.clock)
        self.bus.dispatcher = self._dispatch
        self.nodes: dict[str, SyncNode] = {}
        self.links: dict[tuple[str, str], LinkSpec] = {}
        self.event_log: list[Event] = []
        self._event_seq = 0

    # -- construction --------------------------------------------------------

    def add_node(self, name: str) -> SyncNode:
        name = str(name)
        if name in self.nodes:
            raise ValueError(f"node {name!r} already exists")
        node = SyncNode(name, self.bus, self.clock, emit=self._record_event)
        self.nodes[name] = node
        self._record_event("lab", "node_added", {"node": name})
        return node

    def add_link(self, a: str, b: str, metric: int = 1, up: bool = True) -> LinkSpec:
        key = tuple(sorted((str(a), str(b))))
        spec = LinkSpec(a=key[0], b=key[1], metric=int(metric), up=bool(up))
        self.links[key] = spec
        self.bus.add_link(key[0], key[1])
        if not up:
            self.bus.set_link(key[0], key[1], False)
        self._record_event(
            "lab", "link_added", {"a": spec.a, "b": spec.b, "metric": spec.metric, "up": spec.up}
        )
        return spec

    def connect(self, a: str, b: str) -> None:
        """Bring an adjacency up and start summary exchange on both sides."""
        a, b = str(a), str(b)
        key = tuple(sorted((a, b)))
        if key not in self.links:
            self.add_link(a, b)
        self.bus.set_link(a, b, True)
        self.nodes[a].on_link_up(b)
        self.nodes[b].on_link_up(a)
        self._record_event("lab", "connect", {"a": a, "b": b})

    def disconnect(self, a: str, b: str) -> None:
        a, b = str(a), str(b)
        self.bus.set_link(a, b, False)
        if a in self.nodes and b in self.nodes:
            self.nodes[a].on_link_down(b)
            self.nodes[b].on_link_down(a)
        self._record_event("lab", "disconnect", {"a": a, "b": b})

    def reconnect(self, a: str, b: str) -> None:
        """Convenience alias: link up + fresh adjacency incarnation."""
        self.connect(a, b)

    # -- driving the protocol ------------------------------------------------

    def publish_update(
        self,
        origin: str,
        link_id: str,
        peer: str,
        metric: int = 1,
        up: bool = True,
        tags: tuple[str, ...] = (),
    ) -> tuple[Optional[Advertisement], Optional[ClearRecord]]:
        """Origin-driven normal update (or automatic clear on exhaustion)."""
        node = self.nodes[str(origin)]
        key = stream_key(origin, link_id)
        state = LinkState(peer=str(peer), metric=int(metric), up=bool(up), tags=tuple(tags))
        return node.publish_origin(key, state)

    def inject_advertisement(
        self,
        target: str,
        ad: Advertisement,
        *,
        source: Optional[str] = None,
    ) -> MessageEnvelope:
        """Inject a raw advertisement straight into a node's inbox.

        Used by conflict tests to deliver two divergent copies of the same
        ``(origin, link, gen, seq)`` under exact ordering control.  The
        envelope is marked with the given ``source`` (default ``"injector"``).
        """
        src = source or "injector"
        # Ensure the source name exists as a bus endpoint name (no node needed
        # for direct injection; dispatch routes by dst only).
        env = self.bus.send(src, str(target), LsaMessage(ad=ad), note="inject")
        self.deliver(env.id)
        return env

    def deliver(self, message_id: str) -> MessageEnvelope:
        return self.bus.deliver(message_id)

    def pump(self, max_messages: Optional[int] = None) -> int:
        return self.bus.pump(max_messages=max_messages)

    def pump_until_idle(self, max_rounds: int = 1000) -> int:
        total = 0
        for _ in range(max_rounds):
            n = self.bus.pump()
            total += n
            if n == 0:
                break
        return total

    def advance_clock(self, ticks: int = 1) -> int:
        return self.clock.advance(ticks)

    # -- dispatch / events ---------------------------------------------------

    def _dispatch(self, env: MessageEnvelope) -> None:
        node = self.nodes.get(env.dst)
        if node is None:
            self._record_event(
                "bus", "delivered_to_unknown", {"msg": env.id, "dst": env.dst}
            )
            return
        node.handle(env)

    def _record_event(
        self, node: Optional[str], kind: str, detail: dict[str, Any]
    ) -> Event:
        self._event_seq += 1
        ev = Event(
            seq=self._event_seq,
            tick=self.clock.now,
            kind=kind,
            node=node,
            detail=dict(detail),
        )
        self.event_log.append(ev)
        return ev

    def events_of(self, kind: str, node: Optional[str] = None) -> list[Event]:
        return [
            e for e in self.event_log
            if e.kind == kind and (node is None or e.node == node)
        ]

    def event_index(self, kind: str, **detail_match: Any) -> int:
        """Return the global event seq of the first matching event, or -1."""
        for ev in self.event_log:
            if ev.kind != kind:
                continue
            if all(ev.detail.get(k) == v for k, v in detail_match.items()):
                return ev.seq
        return -1

    # -- inspection / snapshots ---------------------------------------------

    def snapshot(self, node: str) -> NodeSnapshot:
        n = self.nodes[str(node)]
        return NodeSnapshot(
            node=n.name,
            adjacencies={p: a.state.value for p, a in sorted(n.adj.items())},
            edges=n.usable_edges(),
            lsdb=n.lsdb_views(),
            watermarks={k: v for k, v in n.watermarks.items()},
            pending_sync=n.pending_items(),
            conflicts=list(n.conflicts),
            stale_acks=list(n.stale_acks),
            invalid_acks=list(n.invalid_acks),
            mismatched_acks=list(n.mismatched_acks),
            ack_count=sum(len(v) for v in n.ack_ledger.values()),
            event_count=len(n.events),
        )

    def snapshots(self) -> dict[str, NodeSnapshot]:
        return {name: self.snapshot(name) for name in sorted(self.nodes)}

    def usable_edges(self, node: str) -> list[EdgeView]:
        return self.nodes[str(node)].usable_edges()

    def routes(self, node: str, *, undirected: bool = True) -> RouteTable:
        """Shortest-path table computed from this node's usable edges.

        Advertised records are directed ``origin -> peer``; for the symmetric
        point-to-point lab links the default expands each edge in both
        directions.  Pass ``undirected=False`` for strict directed semantics.
        """
        snap = self.snapshot(node)
        edges = list(snap.edges_for_routing())
        if undirected:
            edges.extend(RouteEdge(source=e.target, target=e.source, metric=e.metric) for e in snap.edges)
        return spf(edges, source=str(node))

    def bus_summary(self) -> dict[str, Any]:
        return self.bus.summary()

    def print_event_log(self, limit: Optional[int] = None) -> str:
        events = self.event_log if limit is None else self.event_log[-limit:]
        return "\n".join(e.line() for e in events)
