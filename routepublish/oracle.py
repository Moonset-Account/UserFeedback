"""Routing on the *original* (confidential) network.

This is the reference oracle.  It works on an expanded state graph so that
line identity, boarding/alighting permissions, ticket-dependent edges and
line-to-line transfer times are all modelled exactly:

State ``("at", stop, last_line)``
    The traveller is standing at ``stop``.  ``last_line`` is the line they
    just alighted from (``None`` at journey start).  Boarding line ``L``
    costs the transfer time ``table.minutes(last_line, L)`` (zero at the
    start and for the same line) and is allowed only when the
    ``(L, stop)`` boarding permission permits it.

State ``("on", stop, line)``
    The traveller is aboard ``line`` at ``stop`` (just boarded or just
    arrived over a segment).  They may ride any ticket-allowed outgoing
    segment of that line (cost = segment minutes) or alight where the
    alighting permission permits (zero cost).

Only distances to *public* stops are ever reported, but the search itself
freely traverses internal stops and internal transfers.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Optional

from .model import RouteNetwork

AT = 0
ON = 1

State = tuple[int, str, Optional[str]]


@dataclass(frozen=True)
class OracleResult:
    """Shortest times from one public source for one ticket class."""

    ticket_class: str
    source: str
    initial_line: Optional[str]
    times: dict[str, Optional[float]]
    reachable: dict[str, list[tuple]]  # target -> reconstructed state chain (debug)

    def time_to(self, stop_id: str) -> Optional[float]:
        return self.times.get(stop_id)


class OriginalNetwork:
    """Dijkstra router over the full internal network (the correctness oracle)."""

    def __init__(self, network: RouteNetwork) -> None:
        self.net = network

    # -- core search --------------------------------------------------------

    def _dijkstra(
        self,
        ticket_class: str,
        source: str,
        initial_line: Optional[str] = None,
        *,
        predecessor: bool = False,
    ):
        start: State = (AT, source, initial_line)
        dist: dict[State, float] = {start: 0.0}
        prev: dict[State, tuple[State, object, float]] = {}
        heap: list[tuple[float, int, State]] = [(0.0, 0, start)]
        counter = 0

        while heap:
            d, _, state = heapq.heappop(heap)
            if d != dist.get(state):
                continue
            for nxt, cost, evidence in self._neighbors(state, ticket_class):
                nd = d + cost
                if nd < dist.get(nxt, math.inf):
                    dist[nxt] = nd
                    if predecessor:
                        prev[nxt] = (state, evidence, cost)
                    counter += 1
                    heapq.heappush(heap, (nd, counter, nxt))
        return dist, prev, start

    def _neighbors(self, state: State, ticket_class: str):
        kind, stop, line = state
        if kind == AT:
            # Boarding is fused with taking the first outgoing segment of the
            # chosen line.  This charges the transfer exactly once per real
            # line change and prevents zero-cost board/alight cycles from
            # resetting the "last ridden line" state.
            prev_line = line
            for line_id in sorted(self.net.lines):
                if not self.net.board_allowed(line_id, stop):
                    continue
                transfer_cost = self.net.transfer.minutes(prev_line, line_id)
                for seg in self.net.segments_at(line_id, stop):
                    if ticket_class not in seg.ticket_classes:
                        continue
                    yield (
                        (ON, seg.to_stop, line_id),
                        transfer_cost + float(seg.minutes),
                        ("board_ride", seg.id, transfer_cost),
                    )
            return

        # ON state: ride the next segment of the current line, or alight.
        for seg in self.net.segments_at(line or "", stop):
            if ticket_class not in seg.ticket_classes:
                continue
            yield (ON, seg.to_stop, line), float(seg.minutes), ("ride", seg.id)
        if line is not None and self.net.alight_allowed(line, stop):
            yield (AT, stop, line), 0.0, ("alight", line)

    # -- public API ---------------------------------------------------------

    def shortest_times(
        self,
        ticket_class: str,
        source: str,
        initial_line: Optional[str] = None,
    ) -> dict[str, Optional[float]]:
        """Return ``{public_stop_id: minutes_or_None}`` from ``source``.

        ``initial_line`` seeds the search in the "just alighted from this
        line" state, modelling a continuation query that starts from an
        arrival on a known line.  ``None`` is a fresh start at the stop.
        """
        if source not in self.net.stops:
            raise KeyError(f"unknown stop {source!r}")
        dist, _, _ = self._dijkstra(ticket_class, source, initial_line)
        times: dict[str, Optional[float]] = {}
        for stop in self.net.public_stops():
            best: Optional[float] = None
            candidates = [dist.get((AT, stop.id, None))]
            for line_id in self.net.lines:
                candidates.append(dist.get((AT, stop.id, line_id)))
            for value in candidates:
                if value is not None and (best is None or value < best):
                    best = value
            times[stop.id] = None if best is None or math.isinf(best) else best
        return times

    def all_public_times(
        self,
        ticket_class: str,
        initial_line: Optional[str] = None,
    ) -> dict[str, dict[str, Optional[float]]]:
        """All-pairs public-stop shortest times for one ticket class."""
        return {
            src.id: self.shortest_times(ticket_class, src.id, initial_line)
            for src in self.net.public_stops()
        }

    def shortest_path_events(
        self,
        ticket_class: str,
        source: str,
        target: str,
        initial_line: Optional[str] = None,
    ) -> list[tuple] | None:
        """Reconstruct the internal event chain (diagnostic / oracle only).

        The returned events may reference confidential stops and segment ids;
        this method MUST NOT be used to build published output.
        """
        dist, prev, start = self._dijkstra(
            ticket_class, source, initial_line, predecessor=True
        )
        target_state: State | None = None
        best = math.inf
        for line_id in [None, *self.net.lines]:
            st: State = (AT, target, line_id)
            d = dist.get(st, math.inf)
            if d < best:
                best, target_state = d, st
        if target_state is None or math.isinf(best):
            return None
        events: list[tuple] = []
        cur = target_state
        while cur != start:
            parent, evidence, cost = prev[cur]
            events.append((evidence, cost, cur))
            cur = parent
        events.reverse()
        return events
