"""Contraction of the confidential network into public connections.

A *fragment* is an exact piece of an original journey that runs between two
public-stop alighting events while every intermediate exchange stays inside
the confidential area:

* it starts by boarding line ``first_line`` at public stop ``from_stop``
  (boarding permission checked);
* it rides one or more directed segments, all usable by the queried ticket
  class;
* line changes inside the fragment happen only at **internal** stops and the
  given transfer time is included in the fragment duration;
* it ends by alighting from ``last_line`` at public stop ``to_stop``
  (alighting permission checked).

The endpoints may be the same public stop: a line that leaves a public gate,
traverses the internal depot area and doubles back to the same gate produces
a legitimate ``P -> P`` connection.  Such loop connections are retained —
dropping them would break the line-label/transfer correspondence used when
chaining connections.

For every ticket class and every ``(public origin, first line)`` source we run
a boundary-restricted Dijkstra on the expanded state graph and keep the
cheapest fragment per ``(from, to, first, last)`` key.  Candidates that are
identical in endpoints, labels and duration but feasible for several ticket
classes are merged into one :class:`PublicConnection` whose
``ticket_classes`` lists every class that can use that exact fragment.

Connection ids are freshly minted opaque tokens (``PC0001`` ...) and never
encode internal stops, segments or line topology.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Optional

from .model import RouteNetwork

AT = 0
ON = 1

# Fragment state: (kind, stop_id, line_or_last_line, used_ride)
FState = tuple[int, str, Optional[str], bool]


@dataclass(frozen=True)
class PublicConnection:
    """A published public-to-public connection (safe to publish)."""

    id: str
    from_stop: str
    to_stop: str
    first_line: str
    last_line: str
    minutes: float
    ticket_classes: frozenset[str]

    def to_public_dict(self, net: "RouteNetwork | None" = None) -> dict:
        stop_name = net.stop_name if net is not None else lambda sid: sid
        line_name = net.line_name if net is not None else lambda lid: lid
        return {
            "id": self.id,
            "from_stop": self.from_stop,
            "from_stop_name": stop_name(self.from_stop),
            "to_stop": self.to_stop,
            "to_stop_name": stop_name(self.to_stop),
            "first_line": self.first_line,
            "first_line_name": line_name(self.first_line),
            "last_line": self.last_line,
            "last_line_name": line_name(self.last_line),
            "minutes": _num(self.minutes),
            "ticket_classes": sorted(self.ticket_classes),
        }


@dataclass
class FragmentTrace:
    """Internal-only audit record of the original path behind a connection.

    This object may reference confidential ids; it is never part of the
    published document or of any path description.
    """

    connection_id: str
    from_stop: str
    to_stop: str
    first_line: str
    last_line: str
    minutes: float
    segment_ids: tuple[str, ...] = field(default_factory=tuple)
    internal_transfers: tuple[tuple[str, str, str, float], ...] = field(
        default_factory=tuple
    )

    def to_audit_dict(self) -> dict:
        return {
            "connection_id": self.connection_id,
            "from_stop": self.from_stop,
            "to_stop": self.to_stop,
            "first_line": self.first_line,
            "last_line": self.last_line,
            "minutes": self.minutes,
            "segment_ids": list(self.segment_ids),
            "internal_transfers": [
                {"stop": s, "from_line": a, "to_line": b, "minutes": m}
                for s, a, b, m in self.internal_transfers
            ],
        }


def _num(value: float):
    """Render integral floats as ints for clean public output."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


class ConnectionBuilder:
    """Build the published connection catalogue from a :class:`RouteNetwork`."""

    def __init__(self, network: RouteNetwork) -> None:
        self.net = network
        self._candidates: dict[tuple, set[str]] = {}
        self._trace_seed: dict[tuple, list] = {}

    # -- per-ticket fragment search ----------------------------------------

    def _fragment_search(
        self, ticket: str, origin: str, first_line: str
    ) -> list[tuple]:
        """Return ``(to_stop, last_line, minutes, events)`` best terminals."""
        start: FState = (ON, origin, first_line, False)
        dist: dict[FState, float] = {start: 0.0}
        prev: dict[FState, tuple[FState, tuple, float]] = {}
        heap: list[tuple[float, int, FState]] = [(0.0, 0, start)]
        tie = 0
        terminals: list[tuple] = []

        def relax(nxt: FState, nd: float, entry: tuple) -> None:
            nonlocal tie
            if nd < dist.get(nxt, math.inf):
                dist[nxt] = nd
                prev[nxt] = entry
                tie += 1
                heapq.heappush(heap, (nd, tie, nxt))

        while heap:
            d, _, state = heapq.heappop(heap)
            if d != dist.get(state):
                continue
            kind, stop, line, used = state

            if kind == AT:
                # Boundary rule: at a PUBLIC stop the fragment ends (the
                # public router owns the next boarding + transfer cost).
                # At INTERNAL stops a real line change is folded into this
                # fragment: boarding is fused with the first ridden segment so
                # the transfer fee is charged exactly once and phantom
                # board/alight hops cannot reset the current line.
                if self.net.stops[stop].public:
                    if used:
                        events = self._reconstruct(prev, start, state)
                        terminals.append((stop, line, d, events))
                    continue
                prev_line = line
                for next_line in sorted(self.net.lines):
                    if not self.net.board_allowed(next_line, stop):
                        continue
                    transfer_cost = self.net.transfer.minutes(prev_line, next_line)
                    for seg in self.net.segments_at(next_line, stop):
                        if ticket not in seg.ticket_classes:
                            continue
                        nxt: FState = (ON, seg.to_stop, next_line, True)
                        relax(
                            nxt,
                            d + transfer_cost + float(seg.minutes),
                            (
                                state,
                                (
                                    "transfer_ride",
                                    stop,
                                    prev_line,
                                    next_line,
                                    transfer_cost,
                                    seg.id,
                                    seg.minutes,
                                ),
                                transfer_cost + float(seg.minutes),
                            ),
                        )
                continue

            # ON state: ride segments or permission-gated alighting.
            for seg in self.net.segments_at(line or "", stop):
                if ticket not in seg.ticket_classes:
                    continue
                nxt = (ON, seg.to_stop, line, True)
                relax(
                    nxt,
                    d + float(seg.minutes),
                    (state, ("ride", seg.id, seg.minutes), float(seg.minutes)),
                )
            if line is not None and self.net.alight_allowed(line, stop):
                nxt = (AT, stop, line, used)
                relax(nxt, d, (state, ("alight", stop, line), 0.0))

        # Keep the shortest terminal per ``(to_stop, last_line)``.
        best: dict[tuple[str, str], tuple] = {}
        for to_stop, last_line, minutes, events in terminals:
            key = (to_stop, last_line or "")
            cur = best.get(key)
            if cur is None or minutes < cur[2]:
                best[key] = (to_stop, last_line, minutes, events)
        return list(best.values())

    @staticmethod
    def _reconstruct(prev, start, target) -> list[tuple]:
        events: list[tuple] = []
        cur = target
        guard = 0
        while cur != start:
            parent, evidence, _cost = prev[cur]
            events.append(evidence)
            cur = parent
            guard += 1
            if guard > 10_000:  # pragma: no cover - defensive
                raise RuntimeError("fragment reconstruction cycle")
        events.reverse()
        return events

    # -- catalogue construction --------------------------------------------

    def build(self) -> tuple[list[PublicConnection], dict[str, FragmentTrace]]:
        public_ids = {s.id for s in self.net.public_stops()}
        board_sources: list[tuple[str, str]] = []
        for stop in self.net.public_stops():
            for line in self.net.lines.values():
                if self.net.board_allowed(line.id, stop.id):
                    board_sources.append((stop.id, line.id))
        board_sources.sort()

        for ticket in self.net.ticket_classes:
            for origin, first_line in board_sources:
                for to_stop, last_line, minutes, events in self._fragment_search(
                    ticket, origin, first_line
                ):
                    if to_stop not in public_ids or not last_line:
                        continue
                    key = (origin, to_stop, first_line, last_line, _num(minutes))
                    self._candidates.setdefault(key, set()).add(ticket)
                    # Keep one audit trace per exact candidate key (first seen).
                    if key not in self._trace_seed:
                        self._trace_seed[key] = events

        ordered_keys = sorted(self._candidates)
        connections: list[PublicConnection] = []
        traces: dict[str, FragmentTrace] = {}
        for index, key in enumerate(ordered_keys, start=1):
            origin, to_stop, first_line, last_line, minutes = key
            conn_id = f"PC{index:04d}"
            connections.append(
                PublicConnection(
                    id=conn_id,
                    from_stop=origin,
                    to_stop=to_stop,
                    first_line=first_line,
                    last_line=last_line,
                    minutes=float(minutes),
                    ticket_classes=frozenset(sorted(self._candidates[key])),
                )
            )
            events = self._trace_seed.get(key, [])
            segment_ids: list[str] = []
            transfers: list[tuple[str, str, str, float]] = []
            for ev in events:
                kind = ev[0]
                if kind == "ride":
                    segment_ids.append(ev[1])
                elif kind == "transfer":
                    _, stop, a, b, cost = ev
                    transfers.append((stop, a, b, float(cost)))
                elif kind == "transfer_ride":
                    _, stop, a, b, cost, seg_id, _seg_min = ev
                    segment_ids.append(seg_id)
                    transfers.append((stop, a, b, float(cost)))
            traces[conn_id] = FragmentTrace(
                connection_id=conn_id,
                from_stop=origin,
                to_stop=to_stop,
                first_line=first_line,
                last_line=last_line,
                minutes=float(minutes),
                segment_ids=tuple(segment_ids),
                internal_transfers=tuple(transfers),
            )
        return connections, traces


def build_connections(
    network: RouteNetwork,
) -> tuple[list[PublicConnection], dict[str, FragmentTrace]]:
    """Convenience wrapper around :class:`ConnectionBuilder`."""
    return ConnectionBuilder(network).build()
