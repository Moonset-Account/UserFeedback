"""Core domain objects and the validated :class:`RouteNetwork`.

The library distinguishes *public stops* (公共站, may be published) from
*internal/confidential stops* (内部库区站点, must never appear in any public
artifact).  Everything in this module uses the canonical internal identifiers;
the publishing layer mints opaque public identifiers and only exposes public
stop names.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .errors import RouteDataError
from .transfer import TransferTable

Number = int | float


@dataclass(frozen=True)
class Stop:
    """A stop in the shuttle network.

    ``public=False`` marks a confidential internal depot stop.  Its ``id`` and
    ``name`` are secret tokens that must never reach published output.
    """

    id: str
    name: str
    public: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise RouteDataError(["stop id must be a non-empty string"])
        if not isinstance(self.name, str) or not self.name:
            raise RouteDataError([f"stop {self.id!r}: name must be non-empty"])


@dataclass(frozen=True)
class Line:
    """A directed shuttle line (route)."""

    id: str
    name: str | None = None

    @property
    def display_name(self) -> str:
        return self.name or self.id


@dataclass(frozen=True)
class Segment:
    """One directed ride segment of a line with a travel time.

    ``ticket_classes`` is the set of ticket class ids allowed to traverse this
    edge.  An empty set means "all ticket classes of the network" after
    normalization by :class:`RouteNetwork`.
    """

    id: str
    line_id: str
    from_stop: str
    to_stop: str
    minutes: Number
    ticket_classes: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not self.id:
            raise RouteDataError(["segment id must be non-empty"])
        if not isinstance(self.minutes, (int, float)) or isinstance(self.minutes, bool):
            raise RouteDataError([f"segment {self.id!r}: minutes must be a number"])
        if self.minutes < 0:
            raise RouteDataError(
                [f"segment {self.id!r}: minutes must be non-negative, got {self.minutes}"]
            )
        # Normalise a plain string / list into a frozenset via object.__setattr__
        # because the dataclass is frozen.
        tickets = self.ticket_classes
        if isinstance(tickets, str):
            tickets = frozenset({tickets})
        elif not isinstance(tickets, frozenset):
            tickets = frozenset(tickets)
        object.__setattr__(self, "ticket_classes", tickets)


@dataclass(frozen=True)
class PermissionRule:
    """Boarding/alighting permission for a line at a stop.

    ``line_id=None`` is a stop-wide default for every line.  Lookup order is:
    exact ``(line, stop)`` rule -> stop-wide ``(None, stop)`` rule -> the
    network defaults (both allowed).
    """

    stop_id: str
    can_board: bool = True
    can_alight: bool = True
    line_id: str | None = None


class RouteNetwork:
    """Validated, indexed view of the complete (internal) route input."""

    def __init__(
        self,
        stops: Iterable[Stop],
        lines: Iterable[Line],
        segments: Iterable[Segment],
        permissions: Iterable[PermissionRule] = (),
        transfer: TransferTable | None = None,
        ticket_classes: Collection[str] | None = None,
        *,
        default_board: bool = True,
        default_alight: bool = True,
    ) -> None:
        self.stops: dict[str, Stop] = {}
        for stop in stops:
            if stop.id in self.stops:
                raise RouteDataError([f"duplicate stop id {stop.id!r}"])
            self.stops[stop.id] = stop

        self.lines: dict[str, Line] = {}
        for line in lines:
            if line.id in self.lines:
                raise RouteDataError([f"duplicate line id {line.id!r}"])
            self.lines[line.id] = line

        raw_segments = list(segments)
        problems: list[str] = []
        seen_seg: set[str] = set()
        for seg in raw_segments:
            if seg.id in seen_seg:
                problems.append(f"duplicate segment id {seg.id!r}")
            seen_seg.add(seg.id)
            if seg.line_id not in self.lines:
                problems.append(
                    f"segment {seg.id!r} references unknown line {seg.line_id!r}"
                )
            if seg.from_stop not in self.stops:
                problems.append(
                    f"segment {seg.id!r} references unknown from-stop {seg.from_stop!r}"
                )
            if seg.to_stop not in self.stops:
                problems.append(
                    f"segment {seg.id!r} references unknown to-stop {seg.to_stop!r}"
                )
        if problems:
            raise RouteDataError(problems)

        # Ticket classes: explicit list wins; otherwise the union of segment
        # tags; if nothing tags edges, a single default class is used.
        if ticket_classes:
            classes = list(dict.fromkeys(str(t) for t in ticket_classes))
        else:
            classes = sorted({t for seg in raw_segments for t in seg.ticket_classes})
            if not classes:
                classes = ["default"]
        self.ticket_classes: list[str] = classes
        class_set = frozenset(classes)

        self.segments: list[Segment] = []
        for seg in raw_segments:
            tickets = seg.ticket_classes or class_set
            unknown = tickets - class_set
            if unknown:
                problems.append(
                    f"segment {seg.id!r} uses undeclared ticket class(es) "
                    f"{sorted(unknown)}; declared: {classes}"
                )
            self.segments.append(
                Segment(
                    id=seg.id,
                    line_id=seg.line_id,
                    from_stop=seg.from_stop,
                    to_stop=seg.to_stop,
                    minutes=seg.minutes,
                    ticket_classes=frozenset(tickets & class_set) if seg.ticket_classes
                    else class_set,
                )
            )
        if problems:
            raise RouteDataError(problems)

        self.permissions: list[PermissionRule] = list(permissions)
        for rule in self.permissions:
            if rule.stop_id not in self.stops:
                raise RouteDataError(
                    [f"permission references unknown stop {rule.stop_id!r}"]
                )
            if rule.line_id is not None and rule.line_id not in self.lines:
                raise RouteDataError(
                    [f"permission references unknown line {rule.line_id!r}"]
                )

        self.transfer = transfer or TransferTable()
        self.default_board = bool(default_board)
        self.default_alight = bool(default_alight)

        # Indexes (deterministic ordering everywhere).
        self._perm_exact: dict[tuple[str, str], PermissionRule] = {}
        self._perm_stop: dict[str, PermissionRule] = {}
        for rule in self.permissions:
            if rule.line_id is None:
                self._perm_stop[rule.stop_id] = rule
            else:
                self._perm_exact[(rule.line_id, rule.stop_id)] = rule

        self._segments_by_line_from: dict[tuple[str, str], list[Segment]] = {}
        self._segments_by_line: dict[str, list[Segment]] = {}
        for seg in sorted(self.segments, key=lambda s: s.id):
            self._segments_by_line.setdefault(seg.line_id, []).append(seg)
            self._segments_by_line_from.setdefault(
                (seg.line_id, seg.from_stop), []
            ).append(seg)

    # ---- convenient views -------------------------------------------------

    def public_stops(self) -> list[Stop]:
        return [self.stops[s] for s in sorted(self.stops) if self.stops[s].public]

    def internal_stops(self) -> list[Stop]:
        return [self.stops[s] for s in sorted(self.stops) if not self.stops[s].public]

    def stop_name(self, stop_id: str) -> str:
        return self.stops[stop_id].name

    def line_name(self, line_id: str) -> str:
        return self.lines[line_id].display_name

    def segments_at(self, line_id: str, stop_id: str) -> list[Segment]:
        return self._segments_by_line_from.get((line_id, stop_id), [])

    def segments_of_line(self, line_id: str) -> list[Segment]:
        return self._segments_by_line.get(line_id, [])

    # ---- permissions ------------------------------------------------------

    def permission_rule(self, line_id: str, stop_id: str) -> PermissionRule | None:
        return self._perm_exact.get((line_id, stop_id)) or self._perm_stop.get(stop_id)

    def board_allowed(self, line_id: str, stop_id: str) -> bool:
        rule = self.permission_rule(line_id, stop_id)
        return self.default_board if rule is None else rule.can_board

    def alight_allowed(self, line_id: str, stop_id: str) -> bool:
        rule = self.permission_rule(line_id, stop_id)
        return self.default_alight if rule is None else rule.can_alight

    # ---- serialisation / loading ------------------------------------------

    def public_document_skeleton(self) -> dict[str, Any]:
        """The stop/line part of a publishable document (connections added later)."""
        return {
            "schema": "route-publish/public-map/v1",
            "stops": [
                {"id": s.id, "name": s.name} for s in self.public_stops()
            ],
            "ticket_classes": list(self.ticket_classes),
            "transfer_times": self.transfer.as_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RouteNetwork":
        """Build a network from a plain JSON-compatible mapping.

        Schema (all keys optional except the collections you use)::

            {
              "ticket_classes": ["STANDARD", "VIP"],
              "default_board": true, "default_alight": true,
              "stops":     [{"id": "P1", "name": "东门", "public": true}],
              "lines":     [{"id": "L1", "name": "1号线"}],
              "segments":  [{"id": "E1", "line": "L1", "from": "P1",
                             "to": "I1", "minutes": 4,
                             "ticket_classes": ["STANDARD", "VIP"]}],
              "permissions": [{"line": "L1", "stop": "P1",
                                "board": true, "alight": true}],
              "transfer_times": {"L1->L2": 5},
              "transfer_symmetric": false,
              "default_transfer_minutes": 0
            }
        """
        stops = [
            Stop(
                id=str(s["id"]),
                name=str(s.get("name", s["id"])),
                public=bool(s.get("public", True)),
            )
            for s in data.get("stops", [])
        ]
        lines = [
            Line(id=str(l["id"]), name=(str(l["name"]) if l.get("name") else None))
            for l in data.get("lines", [])
        ]
        segments = []
        for e in data.get("segments", []):
            tickets = e.get("ticket_classes") or e.get("tickets")
            if tickets is None:
                ticket_set: frozenset[str] = frozenset()
            elif isinstance(tickets, str):
                ticket_set = frozenset({tickets})
            else:
                ticket_set = frozenset(str(t) for t in tickets)
            segments.append(
                Segment(
                    id=str(e["id"]),
                    line_id=str(e.get("line", e.get("line_id"))),
                    from_stop=str(e.get("from", e.get("from_stop"))),
                    to_stop=str(e.get("to", e.get("to_stop"))),
                    minutes=e["minutes"],
                    ticket_classes=ticket_set,
                )
            )
        permissions = [
            PermissionRule(
                stop_id=str(p["stop"] if "stop" in p else p["stop_id"]),
                line_id=(
                    None
                    if p.get("line", p.get("line_id")) is None
                    else str(p.get("line", p.get("line_id")))
                ),
                can_board=bool(p.get("board", p.get("can_board", True))),
                can_alight=bool(p.get("alight", p.get("can_alight", True))),
            )
            for p in data.get("permissions", [])
        ]
        transfer_data = data.get("transfer_times", {})
        if isinstance(transfer_data, TransferTable):
            transfer = transfer_data
        else:
            transfer = TransferTable.from_dict(
                dict(transfer_data),
                default_minutes=float(data.get("default_transfer_minutes", 0)),
                symmetric=bool(data.get("transfer_symmetric", False)),
            )
        ticket_classes = data.get("ticket_classes")
        return cls(
            stops=stops,
            lines=lines,
            segments=segments,
            permissions=permissions,
            transfer=transfer,
            ticket_classes=(
                [str(t) for t in ticket_classes] if ticket_classes else None
            ),
            default_board=bool(data.get("default_board", True)),
            default_alight=bool(data.get("default_alight", True)),
        )


class NetworkBuilder:
    """Fluent builder used by tests and by callers constructing networks in code."""

    def __init__(self) -> None:
        self._stops: list[Stop] = []
        self._lines: list[Line] = []
        self._segments: list[Segment] = []
        self._permissions: list[PermissionRule] = []
        self._transfer = TransferTable()
        self._ticket_classes: list[str] | None = None
        self._default_board = True
        self._default_alight = True

    def add_stop(self, stop_id: str, name: str | None = None, *, public: bool = True):
        # Keep duplicates as records so RouteNetwork.validate reports them
        # instead of silently overwriting.
        self._stops.append(Stop(stop_id, name or stop_id, public=public))
        return self

    def add_internal_stop(self, stop_id: str, name: str | None = None):
        return self.add_stop(stop_id, name, public=False)

    def add_line(self, line_id: str, name: str | None = None):
        self._lines.append(Line(line_id, name))
        return self

    def add_segment(
        self,
        segment_id: str,
        line_id: str,
        from_stop: str,
        to_stop: str,
        minutes: Number,
        ticket_classes: Collection[str] | str | None = None,
    ):
        if ticket_classes is None:
            tickets: frozenset[str] = frozenset()
        elif isinstance(ticket_classes, str):
            tickets = frozenset({ticket_classes})
        else:
            tickets = frozenset(ticket_classes)
        self._segments.append(
            Segment(
                id=segment_id,
                line_id=line_id,
                from_stop=from_stop,
                to_stop=to_stop,
                minutes=minutes,
                ticket_classes=tickets,
            )
        )
        return self

    def set_permission(
        self,
        stop_id: str,
        line_id: str | None = None,
        *,
        board: bool = True,
        alight: bool = True,
    ):
        self._permissions.append(
            PermissionRule(
                stop_id=stop_id,
                line_id=line_id,
                can_board=board,
                can_alight=alight,
            )
        )
        return self

    def set_transfer(self, from_line: str, to_line: str, minutes: Number):
        self._transfer.add(from_line, to_line, minutes)
        return self

    def set_transfer_table(self, table: TransferTable):
        self._transfer = table
        return self

    def set_ticket_classes(self, classes: Collection[str]):
        self._ticket_classes = list(classes)
        return self

    def set_default_permissions(self, *, board: bool = True, alight: bool = True):
        self._default_board = board
        self._default_alight = alight
        return self

    def build(self) -> RouteNetwork:
        return RouteNetwork(
            stops=self._stops,
            lines=self._lines,
            segments=self._segments,
            permissions=self._permissions,
            transfer=self._transfer,
            ticket_classes=self._ticket_classes,
            default_board=self._default_board,
            default_alight=self._default_alight,
        )
