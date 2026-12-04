"""Routing on the *published* public graph.

The public graph is a catalogue of :class:`PublicConnection` edges.  Routing
uses the connection labels exactly like the original state graph:

* state ``(stop, last_line)`` means the traveller is at a public stop after
  arriving on ``last_line`` (``None`` at a fresh journey start);
* taking connection ``C`` whose ``first_line`` is ``F`` adds the transfer
  time ``table.minutes(last_line, F)`` (zero at start / same line) plus
  ``C.minutes``;
* the resulting state is ``(C.to_stop, C.last_line)``.

Thus chaining connections at public stops reproduces the original transfer
table accounting, while every compressed connection already contains the
rides and any transfers that happened inside the confidential area.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Optional

from .contraction import PublicConnection
from .model import RouteNetwork

PState = tuple[str, Optional[str]]


@dataclass(frozen=True)
class Leg:
    """One published connection in a route plan (all fields are public-safe)."""

    connection_id: str
    from_stop: str
    to_stop: str
    first_line: str
    last_line: str
    connection_minutes: float
    transfer_minutes: float
    transfer_from_line: Optional[str]

    def to_public_dict(self, net: "RouteNetwork | None" = None) -> dict:
        if net is None:
            return {
                "connection_id": self.connection_id,
                "from_stop": self.from_stop,
                "to_stop": self.to_stop,
                "first_line": self.first_line,
                "last_line": self.last_line,
                "connection_minutes": _num(self.connection_minutes),
                "transfer_minutes": _num(self.transfer_minutes),
                "transfer_from_line": self.transfer_from_line,
            }
        return {
            "connection_id": self.connection_id,
            "from_stop": self.from_stop,
            "from_stop_name": net.stop_name(self.from_stop),
            "to_stop": self.to_stop,
            "to_stop_name": net.stop_name(self.to_stop),
            "first_line": self.first_line,
            "first_line_name": net.line_name(self.first_line),
            "last_line": self.last_line,
            "last_line_name": net.line_name(self.last_line),
            "connection_minutes": _num(self.connection_minutes),
            "transfer_minutes": _num(self.transfer_minutes),
            "transfer_from_line": self.transfer_from_line,
            "transfer_from_line_name": (
                net.line_name(self.transfer_from_line)
                if self.transfer_from_line is not None
                else None
            ),
        }


@dataclass(frozen=True)
class RoutePlan:
    """A public route plan with a human-readable, confidentiality-safe text."""

    ticket_class: str
    source: str
    target: str
    total_minutes: float
    legs: tuple[Leg, ...]
    description: str

    def to_public_dict(self, net: RouteNetwork | None = None) -> dict:
        legs = [leg.to_public_dict(net) if net else vars(leg).copy() for leg in self.legs]
        return {
            "schema": "route-publish/route-plan/v1",
            "ticket_class": self.ticket_class,
            "source": self.source,
            "target": self.target,
            "total_minutes": _num(self.total_minutes),
            "legs": legs,
            "description": self.description,
        }


def _num(value: float):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _fmt_minutes(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return f"{value:g}"


class PublishedMap:
    """Router over a published connection catalogue."""

    def __init__(self, network: RouteNetwork, connections: list[PublicConnection]):
        self.net = network
        self.connections: list[PublicConnection] = list(connections)
        self._by_ticket: dict[str, list[PublicConnection]] = {}
        for conn in self.connections:
            for ticket in conn.ticket_classes:
                self._by_ticket.setdefault(ticket, []).append(conn)
        for ticket_conns in self._by_ticket.values():
            ticket_conns.sort(key=lambda c: c.id)

    # -- catalogue views ----------------------------------------------------

    def connections_for(self, ticket_class: str) -> list[PublicConnection]:
        return list(self._by_ticket.get(ticket_class, []))

    def connections_from(self, stop_id: str, ticket_class: str) -> list[PublicConnection]:
        return [
            c
            for c in self.connections_for(ticket_class)
            if c.from_stop == stop_id
        ]

    def public_document(self) -> dict:
        """The complete publishable JSON document (no confidential data)."""
        referenced_lines: set[str] = set()
        for conn in self.connections:
            referenced_lines.add(conn.first_line)
            referenced_lines.add(conn.last_line)
        doc = self.net.public_document_skeleton()
        doc["lines"] = [
            {"id": lid, "name": self.net.line_name(lid)}
            for lid in sorted(referenced_lines)
            if lid in self.net.lines
        ]
        doc["connections"] = [c.to_public_dict(self.net) for c in self.connections]
        return doc

    # -- routing ------------------------------------------------------------

    def _dijkstra(
        self,
        ticket_class: str,
        source: str,
        initial_line: Optional[str] = None,
        *,
        reconstruct: bool = False,
    ):
        start: PState = (source, initial_line)
        dist: dict[PState, float] = {start: 0.0}
        prev: dict[PState, tuple[PState, PublicConnection, float]] = {}
        heap: list[tuple[float, int, PState]] = [(0.0, 0, start)]
        tie = 0

        while heap:
            d, _, state = heapq.heappop(heap)
            if d != dist.get(state):
                continue
            stop, last_line = state
            for conn in self.connections_for(ticket_class):
                if conn.from_stop != stop:
                    continue
                transfer = self.net.transfer.minutes(last_line, conn.first_line)
                nd = d + transfer + float(conn.minutes)
                nxt: PState = (conn.to_stop, conn.last_line)
                if nd < dist.get(nxt, math.inf):
                    dist[nxt] = nd
                    if reconstruct:
                        prev[nxt] = (state, conn, transfer)
                    tie += 1
                    heapq.heappush(heap, (nd, tie, nxt))
        return dist, prev, start

    def shortest_times(
        self,
        ticket_class: str,
        source: str,
        initial_line: Optional[str] = None,
    ) -> dict[str, Optional[float]]:
        """Public-graph shortest times to every public stop."""
        if source not in self.net.stops or not self.net.stops[source].public:
            raise KeyError(f"source must be a public stop, got {source!r}")
        dist, _, _ = self._dijkstra(ticket_class, source, initial_line)
        times: dict[str, Optional[float]] = {}
        for stop in self.net.public_stops():
            best: Optional[float] = dist.get((stop.id, None))
            for line_id in self.net.lines:
                value = dist.get((stop.id, line_id))
                if value is not None and (best is None or value < best):
                    best = value
            times[stop.id] = None if best is None or math.isinf(best) else best
        return times

    def all_public_times(
        self,
        ticket_class: str,
        initial_line: Optional[str] = None,
    ) -> dict[str, dict[str, Optional[float]]]:
        return {
            src.id: self.shortest_times(ticket_class, src.id, initial_line)
            for src in self.net.public_stops()
        }

    def plan(
        self,
        ticket_class: str,
        source: str,
        target: str,
        initial_line: Optional[str] = None,
    ) -> Optional[RoutePlan]:
        """Build the safest public route plan, or ``None`` if unreachable."""
        dist, prev, start = self._dijkstra(
            ticket_class, source, initial_line, reconstruct=True
        )
        target_state: PState | None = None
        best = math.inf
        for line_id in [None, *self.net.lines]:
            st: PState = (target, line_id)
            d = dist.get(st, math.inf)
            if d < best:
                best, target_state = d, st
        if target_state is None or math.isinf(best):
            return None

        chain: list[Leg] = []
        cur = target_state
        guard = 0
        while cur != start:
            parent, conn, transfer = prev[cur]
            chain.append(
                Leg(
                    connection_id=conn.id,
                    from_stop=conn.from_stop,
                    to_stop=conn.to_stop,
                    first_line=conn.first_line,
                    last_line=conn.last_line,
                    connection_minutes=float(conn.minutes),
                    transfer_minutes=float(transfer),
                    transfer_from_line=parent[1],
                )
            )
            cur = parent
            guard += 1
            if guard > 10_000:  # pragma: no cover - defensive
                raise RuntimeError("public route reconstruction cycle")
        chain.reverse()

        description = self._describe(ticket_class, source, target, best, chain)
        return RoutePlan(
            ticket_class=ticket_class,
            source=source,
            target=target,
            total_minutes=best,
            legs=tuple(chain),
            description=description,
        )

    def plan_sequence(
        self,
        ticket_class: str,
        connection_ids: list[str] | tuple[str, ...],
        initial_line: Optional[str] = None,
    ) -> RoutePlan:
        """Assemble an explicit ordered chain of published connections.

        Useful for auditing a specific published itinerary (e.g. a loop
        connection followed by a transfer connection).  The chain must be
        contiguous (``to_stop`` of one connection equals ``from_stop`` of the
        next) and every connection must be usable by ``ticket_class``.
        """
        by_id = {c.id: c for c in self.connections}
        visible = set(self._by_ticket.get(ticket_class, []))
        legs: list[Leg] = []
        last_line = initial_line
        total = 0.0
        source: Optional[str] = None
        target: Optional[str] = None
        for cid in connection_ids:
            conn = by_id.get(cid)
            if conn is None:
                raise KeyError(f"unknown public connection id {cid!r}")
            if conn not in visible:
                raise ValueError(
                    f"connection {cid!r} is not available for ticket {ticket_class!r}"
                )
            if source is None:
                source = conn.from_stop
            elif legs[-1].to_stop != conn.from_stop:
                raise ValueError(
                    f"chain not contiguous: {legs[-1].connection_id} ends at "
                    f"{legs[-1].to_stop!r} but {cid} starts at {conn.from_stop!r}"
                )
            transfer = self.net.transfer.minutes(last_line, conn.first_line)
            total += transfer + float(conn.minutes)
            legs.append(
                Leg(
                    connection_id=conn.id,
                    from_stop=conn.from_stop,
                    to_stop=conn.to_stop,
                    first_line=conn.first_line,
                    last_line=conn.last_line,
                    connection_minutes=float(conn.minutes),
                    transfer_minutes=float(transfer),
                    transfer_from_line=last_line,
                )
            )
            last_line = conn.last_line
            target = conn.to_stop
        if source is None or target is None:
            raise ValueError("plan_sequence requires at least one connection")
        description = self._describe(
            ticket_class, source, target, total, legs
        )
        return RoutePlan(
            ticket_class=ticket_class,
            source=source,
            target=target,
            total_minutes=total,
            legs=tuple(legs),
            description=description,
        )

    # -- safe natural-language description ----------------------------------

    def _describe(
        self,
        ticket_class: str,
        source: str,
        target: str,
        total: float,
        legs: list[Leg],
    ) -> str:
        src_name = self.net.stop_name(source)
        sentences: list[str] = []
        for index, leg in enumerate(legs):
            origin_name = self.net.stop_name(leg.from_stop)
            dest_name = self.net.stop_name(leg.to_stop)
            first_name = self.net.line_name(leg.first_line)
            cid = leg.connection_id
            same_line = leg.transfer_from_line == leg.first_line
            if index == 0:
                if leg.transfer_from_line is not None and not same_line and leg.transfer_minutes > 0:
                    prev_name = self.net.line_name(leg.transfer_from_line)
                    lead = (
                        f"由 {prev_name} 在 {origin_name} 换乘 {first_name}"
                        f"（换乘 {_fmt_minutes(leg.transfer_minutes)} 分钟）"
                    )
                elif leg.transfer_from_line is not None and same_line:
                    lead = f"在 {origin_name} 继续搭乘 {first_name}"
                else:
                    lead = f"在 {origin_name} 搭乘 {first_name}"
            elif same_line:
                lead = f"在 {origin_name} 继续搭乘 {first_name}"
            else:
                lead = (
                    f"在 {origin_name} 换乘 {first_name}"
                    f"（换乘 {_fmt_minutes(leg.transfer_minutes)} 分钟）"
                )
            if leg.from_stop == leg.to_stop:
                move = (
                    f"经公开连接 {cid} 从 {origin_name} 出发并返回 {dest_name}，"
                    f"乘车 {_fmt_minutes(leg.connection_minutes)} 分钟"
                )
            else:
                move = (
                    f"经公开连接 {cid} 前往 {dest_name}，"
                    f"乘车 {_fmt_minutes(leg.connection_minutes)} 分钟"
                )
            if leg.first_line != leg.last_line:
                move += (
                    f"（该连接内由 {first_name} 接续至 "
                    f"{self.net.line_name(leg.last_line)}）"
                )
            sentences.append(f"{lead}，{move}")
        if not sentences:
            # source == target with zero legs
            sentences.append(f"起点与终点均为 {src_name}，无需乘车")
        sentences.append(f"全程最短时间 {_fmt_minutes(total)} 分钟（票类 {ticket_class}）")
        return "；".join(sentences) + "。"
