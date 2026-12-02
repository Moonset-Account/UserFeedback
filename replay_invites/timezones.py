"""Offset conversion tables with explicit DST overlap (early/late) resolution.

The replay module never relies on the host's timezone database: every timezone
is described by an explicit *offset conversion table* supplied with the input.

A table is a sorted list of :class:`OffsetRule` rows.  Each row says: from the
UTC instant ``at_utc`` onwards, local wall time equals ``UTC + offset_minutes``
(until the next row).  This is the same transition model used by tzdata and it
makes the fall-back "repeated hour" unambiguous to enumerate.

When a naive local wall time maps to two UTC instants (the overlap at the end
of DST), the zone's ``overlap_policy`` (``"early"`` or ``"late"``) selects the
first / second pass through the repeated hour.  A wall time that maps to no
UTC instant (the spring-forward gap) raises :class:`LocalTimeGapError`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional, Union

UTC = timezone.utc

OverlapPolicy = Literal["early", "late"]

TimestampInput = Union[str, datetime, dict[str, Any]]


class TimezoneTableError(ValueError):
    """Base class for timezone table problems."""


class UnknownZoneError(TimezoneTableError):
    """A referenced timezone name is absent from the conversion tables."""


class LocalTimeGapError(TimezoneTableError):
    """A naive local wall time does not exist (spring-forward gap)."""

    def __init__(self, local: datetime, zone_name: str):
        self.local = local
        self.zone_name = zone_name
        super().__init__(
            f"local time {local.isoformat()} does not exist in zone {zone_name!r} "
            "(it falls in a spring-forward gap)"
        )


def parse_iso_instant(value: str) -> datetime:
    """Parse an ISO-8601 absolute timestamp and return an aware UTC datetime.

    A trailing ``Z`` is accepted (Python 3.11 handles it, but we normalise
    explicitly so the behaviour is obvious).  Naive strings are rejected:
    use :func:`parse_naive_local` plus a zone table for wall times.
    """
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise TimezoneTableError(
            f"timestamp {value!r} has no UTC offset; a bare wall time needs a "
            "timezone table entry (use a {'local': ..., 'tz': ...} object)"
        )
    return parsed.astimezone(UTC)


def parse_naive_local(value: str) -> datetime:
    """Parse an ISO-8601 wall-clock string into a naive datetime."""
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is not None:
        raise TimezoneTableError(
            f"wall time {value!r} must be naive (no offset); absolute instants "
            "belong in received_at/as_of fields"
        )
    return parsed


def utc_iso(value: datetime) -> str:
    """Render an aware datetime as a UTC ISO string with a trailing ``Z``."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class OffsetRule:
    """One row of an offset conversion table.

    ``at_utc`` is the aware UTC instant at which ``offset_minutes`` begins to
    apply.  The row stays valid until the next row's ``at_utc`` (exclusive).
    """

    at_utc: datetime
    offset_minutes: int
    abbr: str = ""

    @property
    def offset(self) -> timedelta:
        return timedelta(minutes=self.offset_minutes)


@dataclass(frozen=True)
class ResolvedInstant:
    """The result of resolving a naive local wall time through a table."""

    local: datetime
    utc: datetime
    offset_minutes: int
    abbr: str
    #: ``"unique"`` for a single mapping, otherwise the chosen pass label
    #: (``"early"`` / ``"late"``).
    pass_label: str
    candidate_count: int

    @property
    def offset(self) -> timedelta:
        return timedelta(minutes=self.offset_minutes)


class ZoneTable:
    """An immutable-in-practice offset conversion table for one timezone."""

    def __init__(
        self,
        name: str,
        rules: list[OffsetRule] | tuple[OffsetRule, ...],
        overlap_policy: OverlapPolicy = "early",
    ):
        if not rules:
            raise TimezoneTableError(f"zone {name!r} has an empty offset table")
        if overlap_policy not in ("early", "late"):
            raise TimezoneTableError(
                f"zone {name!r}: overlap_policy must be 'early' or 'late', "
                f"got {overlap_policy!r}"
            )
        self.name = name
        self.rules: tuple[OffsetRule, ...] = tuple(
            sorted(rules, key=lambda r: r.at_utc)
        )
        self.overlap_policy: OverlapPolicy = overlap_policy

    @classmethod
    def from_dict(cls, name: str, raw: dict[str, Any]) -> "ZoneTable":
        rules = []
        for row in raw.get("rules", []):
            rules.append(
                OffsetRule(
                    at_utc=parse_iso_instant(row["at_utc"]),
                    offset_minutes=int(row["offset_minutes"]),
                    abbr=str(row.get("abbr", "")),
                )
            )
        return cls(
            name=name,
            rules=rules,
            overlap_policy=str(raw.get("overlap_policy", "early")),  # type: ignore[arg-type]
        )

    def rule_for_utc(self, utc_dt: datetime) -> OffsetRule:
        """Return the offset rule in effect at an aware UTC instant."""
        if utc_dt.tzinfo is None:
            utc_dt = utc_dt.replace(tzinfo=UTC)
        instant = utc_dt.astimezone(UTC)
        current = self.rules[0]
        for rule in self.rules:
            if rule.at_utc <= instant:
                current = rule
            else:
                break
        return current

    def utc_to_wall(self, utc_dt: datetime) -> tuple[datetime, OffsetRule]:
        """Convert an aware UTC instant to ``(naive local wall, rule)``."""
        rule = self.rule_for_utc(utc_dt)
        wall = (utc_dt.astimezone(UTC) + rule.offset).replace(tzinfo=None)
        return wall, rule

    def local_candidates(self, local_wall: datetime) -> list[ResolvedInstant]:
        """Enumerate every UTC instant the naive wall time can denote."""
        if local_wall.tzinfo is not None:
            raise TimezoneTableError("local_candidates expects a naive datetime")
        candidates: list[ResolvedInstant] = []
        for index, rule in enumerate(self.rules):
            candidate_utc = (local_wall - rule.offset).replace(tzinfo=UTC)
            next_at = (
                self.rules[index + 1].at_utc
                if index + 1 < len(self.rules)
                else datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)
            )
            if rule.at_utc <= candidate_utc < next_at:
                candidates.append(
                    ResolvedInstant(
                        local=local_wall,
                        utc=candidate_utc,
                        offset_minutes=rule.offset_minutes,
                        abbr=rule.abbr,
                        pass_label="unique",
                        candidate_count=0,
                    )
                )
        candidates.sort(key=lambda r: r.utc)
        count = len(candidates)
        return [
            ResolvedInstant(
                local=c.local,
                utc=c.utc,
                offset_minutes=c.offset_minutes,
                abbr=c.abbr,
                pass_label=c.pass_label if count == 1 else "overlap",
                candidate_count=count,
            )
            for c in candidates
        ]

    def resolve_local(
        self,
        local_wall: datetime,
        policy: Optional[OverlapPolicy] = None,
    ) -> ResolvedInstant:
        """Resolve a naive wall time, applying the overlap early/late flag.

        Raises :class:`LocalTimeGapError` when the wall time is in a gap.
        """
        candidates = self.local_candidates(local_wall)
        if not candidates:
            raise LocalTimeGapError(local_wall, self.name)
        if len(candidates) == 1:
            only = candidates[0]
            return ResolvedInstant(
                local=only.local,
                utc=only.utc,
                offset_minutes=only.offset_minutes,
                abbr=only.abbr,
                pass_label="unique",
                candidate_count=1,
            )
        chosen_policy: OverlapPolicy = policy or self.overlap_policy
        if chosen_policy == "early":
            chosen = candidates[0]  # earliest UTC pass = first time the wall is seen
        elif chosen_policy == "late":
            chosen = candidates[-1]  # latest UTC pass = second repeated hour
        else:  # pragma: no cover - guarded by ZoneTable.__init__
            raise TimezoneTableError(f"unknown overlap policy {chosen_policy!r}")
        return ResolvedInstant(
            local=local_wall,
            utc=chosen.utc,
            offset_minutes=chosen.offset_minutes,
            abbr=chosen.abbr,
            pass_label=chosen_policy,
            candidate_count=len(candidates),
        )


class TimezoneRegistry:
    """Lookup of named :class:`ZoneTable` objects plus timestamp coercion."""

    def __init__(self, zones: Optional[dict[str, ZoneTable]] = None):
        self._zones: dict[str, ZoneTable] = dict(zones or {})

    @classmethod
    def from_dict(cls, raw: dict[str, dict[str, Any]]) -> "TimezoneRegistry":
        return cls({name: ZoneTable.from_dict(name, spec) for name, spec in raw.items()})

    def add(self, zone: ZoneTable) -> None:
        self._zones[zone.name] = zone

    def names(self) -> list[str]:
        return sorted(self._zones)

    def get(self, name: str) -> ZoneTable:
        try:
            return self._zones[name]
        except KeyError as exc:
            raise UnknownZoneError(
                f"timezone {name!r} has no offset conversion table; "
                f"known zones: {', '.join(self.names()) or '(none)'}"
            ) from exc

    def resolve(
        self,
        zone_name: str,
        local_wall: datetime,
        policy: Optional[OverlapPolicy] = None,
    ) -> ResolvedInstant:
        return self.get(zone_name).resolve_local(local_wall, policy)

    def utc_to_wall(self, zone_name: str, utc_dt: datetime) -> tuple[datetime, OffsetRule]:
        return self.get(zone_name).utc_to_wall(utc_dt)


def coerce_instant(value: TimestampInput, registry: TimezoneRegistry,
                   default_zone: Optional[str] = None) -> datetime:
    """Normalise an input timestamp to an aware UTC datetime.

    Accepted forms:
      * an ISO-8601 string with an offset or ``Z`` (absolute instant);
      * a :class:`datetime` (aware, or naive interpreted in ``default_zone``);
      * a mapping ``{"local": "2026-11-01T01:30:00", "tz": "TZ/East",
        "overlap_policy": "early"}`` resolved through the table.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            if default_zone is None:
                raise TimezoneTableError(
                    "naive datetime timestamp requires default_zone to resolve it"
                )
            return registry.resolve(default_zone, value).utc
        return value.astimezone(UTC)
    if isinstance(value, str):
        return parse_iso_instant(value)
    if isinstance(value, dict):
        wall = parse_naive_local(str(value["local"]))
        zone_name = value.get("tz") or default_zone
        if not zone_name:
            raise TimezoneTableError(
                f"local timestamp {value!r} needs a 'tz' timezone table reference"
            )
        policy = value.get("overlap_policy")
        return registry.resolve(str(zone_name), wall, policy).utc  # type: ignore[arg-type]
    raise TypeError(f"cannot interpret timestamp of type {type(value).__name__}")
