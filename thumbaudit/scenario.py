"""Scenario construction, consistency validation and JSON parsing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import AuditValidationError, ScenarioFormatError
from .model import (
    SENSITIVITIES,
    CacheEntry,
    Event,
    Grant,
    LockScreen,
    Redact,
    Rename,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
    Window,
)

# Deterministic ordering for events sharing the same tick.  A late arrival is
# applied before a redaction so that "arrived at t, redacted at t" is redacted.
_EVENT_PRIORITY = {
    ThumbnailArrival: 0,
    Redact: 1,
    Rename: 2,
    LockScreen: 3,
    UnlockScreen: 4,
}


@dataclass(frozen=True)
class _Index:
    thumbnails: dict[str, Thumbnail]
    sessions: dict[str, Session]
    windows: dict[str, Window]


def _require_int(value: Any, where: str, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise AuditValidationError(f"{where}: expected an integer, got {value!r}")
    if value < minimum:
        raise AuditValidationError(f"{where}: must be >= {minimum}, got {value}")
    return value


def _require_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise AuditValidationError(f"{where}: expected a non-empty string, got {value!r}")
    return value


def _optional_int(value: Any, where: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, where)


def _unique(items: Iterable[Any], attr: str, label: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        key = getattr(item, attr)
        if key in out:
            raise AuditValidationError(f"duplicate {label} id {key!r}")
        out[key] = item
    return out


class Scenario:
    """Validated, canonicalised scenario ready for replay."""

    __slots__ = (
        "name",
        "thumbnails",
        "sessions",
        "windows",
        "caches",
        "grants",
        "events",
        "tick_limit",
        "_index",
    )

    def __init__(
        self,
        *,
        name: str,
        thumbnails: Sequence[Thumbnail],
        sessions: Sequence[Session],
        windows: Sequence[Window],
        caches: Sequence[CacheEntry],
        grants: Sequence[Grant],
        events: Sequence[Event],
        tick_limit: int | None = None,
    ) -> None:
        self.name = _require_str(name, "scenario.name")
        self.thumbnails = tuple(thumbnails)
        self.sessions = tuple(sessions)
        self.windows = tuple(windows)
        self.caches = tuple(caches)
        self.grants = tuple(grants)
        self.events = tuple(events)
        self.tick_limit = tick_limit
        self._validate()

    # -- validation -----------------------------------------------------

    def _validate(self) -> None:
        thumbnails = _unique(self.thumbnails, "thumbnail_id", "thumbnail")
        sessions = _unique(self.sessions, "session_id", "session")
        windows = _unique(self.windows, "window_id", "window")
        index = _Index(thumbnails, sessions, windows)
        self._index = index

        for thumb in self.thumbnails:
            self._validate_thumbnail(thumb)
        for session in self.sessions:
            self._validate_session(session)
        self._validate_session_overlap()
        for window in self.windows:
            self._validate_window(window, index)
        self._validate_cache_entries(index)
        self._validate_grants(index)

        self.events = self._canonical_events(index)
        self._validate_event_stream(index)
        self._resolve_tick_limit()

    def _validate_thumbnail(self, thumb: Thumbnail) -> None:
        _require_str(thumb.thumbnail_id, "thumbnail.thumbnail_id")
        _require_int(thumb.width, f"thumbnail {thumb.thumbnail_id}.width", minimum=1)
        _require_int(thumb.height, f"thumbnail {thumb.thumbnail_id}.height", minimum=1)
        _require_str(thumb.source, f"thumbnail {thumb.thumbnail_id}.source")
        if thumb.sensitivity not in SENSITIVITIES:
            raise AuditValidationError(
                f"thumbnail {thumb.thumbnail_id}: sensitivity must be one of "
                f"{sorted(SENSITIVITIES)}, got {thumb.sensitivity!r}"
            )
        if thumb.redacted:
            if thumb.sensitivity != "public":
                raise AuditValidationError(
                    f"thumbnail {thumb.thumbnail_id}: a redacted replacement "
                    "must be public"
                )
        elif thumb.redacted_from is not None:
            raise AuditValidationError(
                f"thumbnail {thumb.thumbnail_id}: redacted_from is only valid "
                "on a redacted replacement"
            )

    def _validate_session(self, session: Session) -> None:
        _require_str(session.session_id, "session.session_id")
        _require_str(session.principal, f"session {session.session_id}.principal")
        _require_int(session.start, f"session {session.session_id}.start")
        if session.end is not None:
            _require_int(session.end, f"session {session.session_id}.end")
            if session.end <= session.start:
                raise AuditValidationError(
                    f"session {session.session_id}: end must be after start"
                )

    def _validate_session_overlap(self) -> None:
        ordered = sorted(self.sessions, key=lambda s: (s.start, s.end or 1 << 62))
        for earlier, later in zip(ordered, ordered[1:]):
            earlier_end = earlier.end if earlier.end is not None else 1 << 62
            if later.start < earlier_end:
                raise AuditValidationError(
                    f"sessions {earlier.session_id!r} and {later.session_id!r} "
                    "overlap; a shared workstation has one active session per tick"
                )

    def _validate_window(self, window: Window, index: _Index) -> None:
        _require_str(window.window_id, "window.window_id")
        if window.session_id not in index.sessions:
            raise AuditValidationError(
                f"window {window.window_id}: unknown session {window.session_id!r}"
            )
        _require_int(window.opened_at, f"window {window.window_id}.opened_at")
        if window.closed_at is not None:
            _require_int(window.closed_at, f"window {window.window_id}.closed_at")
            if window.closed_at <= window.opened_at:
                raise AuditValidationError(
                    f"window {window.window_id}: closed_at must be after opened_at"
                )
        if window.thumbnail_id is not None:
            if window.thumbnail_id not in index.thumbnails:
                raise AuditValidationError(
                    f"window {window.window_id}: unknown thumbnail "
                    f"{window.thumbnail_id!r}"
                )

    def _validate_cache_entries(self, index: _Index) -> None:
        seen: set[tuple[str, str]] = set()
        for entry in self.caches:
            key = (entry.cache_id, entry.entry_id)
            if key in seen:
                raise AuditValidationError(
                    f"duplicate cache entry {entry.cache_id}/{entry.entry_id}"
                )
            seen.add(key)
            _require_str(entry.cache_id, "cache.cache_id")
            _require_str(entry.entry_id, "cache.entry_id")
            _require_int(entry.added_at, f"cache {entry.entry_id}.added_at")
            if (entry.window_id is None) == (entry.thumbnail_id is None):
                raise AuditValidationError(
                    f"cache {entry.entry_id}: exactly one of window_id or "
                    "thumbnail_id must be set"
                )
            if entry.window_id is not None and entry.window_id not in index.windows:
                raise AuditValidationError(
                    f"cache {entry.entry_id}: unknown window {entry.window_id!r}"
                )
            if (
                entry.thumbnail_id is not None
                and entry.thumbnail_id not in index.thumbnails
            ):
                raise AuditValidationError(
                    f"cache {entry.entry_id}: unknown thumbnail "
                    f"{entry.thumbnail_id!r}"
                )
            if entry.window_id is not None:
                if entry.origin_session_id is not None:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: origin_session_id is derived "
                        "from window_id and must not be set"
                    )
                window = index.windows[entry.window_id]
                if entry.added_at < window.opened_at:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: added_at precedes the window "
                        "it references"
                    )
                if window.closed_at is not None and entry.added_at >= window.closed_at:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: added_at is after the window "
                        "it references closed"
                    )
            else:
                if entry.origin_session_id is None:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: an explicit thumbnail binding "
                        "requires origin_session_id so provenance is known"
                    )
                if entry.origin_session_id not in index.sessions:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: unknown origin session "
                        f"{entry.origin_session_id!r}"
                    )
            if entry.evicted_at is not None:
                _require_int(entry.evicted_at, f"cache {entry.entry_id}.evicted_at")
                if entry.evicted_at <= entry.added_at:
                    raise AuditValidationError(
                        f"cache {entry.entry_id}: evicted_at must be after added_at"
                    )

    def _validate_grants(self, index: _Index) -> None:
        seen: set[tuple[str, str, int]] = set()
        for grant in self.grants:
            if grant.thumbnail_id not in index.thumbnails:
                raise AuditValidationError(
                    f"grant: unknown thumbnail {grant.thumbnail_id!r}"
                )
            if grant.session_id not in index.sessions:
                raise AuditValidationError(
                    f"grant: unknown session {grant.session_id!r}"
                )
            _require_int(grant.granted_at, "grant.granted_at")
            _require_int(grant.expires_at, "grant.expires_at")
            if grant.expires_at <= grant.granted_at:
                raise AuditValidationError(
                    f"grant for {grant.thumbnail_id}: expires_at must be after "
                    "granted_at"
                )
            key = (grant.thumbnail_id, grant.session_id, grant.granted_at)
            if key in seen:
                raise AuditValidationError(f"duplicate grant {key}")
            seen.add(key)

    def _canonical_events(self, index: _Index) -> tuple[Event, ...]:
        seen: set[tuple[type, int, str]] = set()
        for event in self.events:
            _require_int(event.at, f"{type(event).__name__}.at")
            if isinstance(event, ThumbnailArrival):
                key: tuple[type, int, str] = (type(event), event.at, event.window_id)
                self._validate_arrival(event, index)
            elif isinstance(event, Redact):
                key = (type(event), event.at, event.thumbnail_id)
                self._validate_redact(event, index)
            elif isinstance(event, Rename):
                key = (type(event), event.at, event.thumbnail_id)
                self._validate_rename(event, index)
            elif isinstance(event, LockScreen):
                key = (type(event), event.at, "")
            else:
                key = (type(event), event.at, "")
            if key in seen:
                raise AuditValidationError(f"duplicate event {key}")
            seen.add(key)
        return tuple(
            sorted(
                self.events,
                key=lambda e: (e.at, _EVENT_PRIORITY[type(e)]),
            )
        )

    def _validate_arrival(self, event: ThumbnailArrival, index: _Index) -> None:
        window = index.windows.get(event.window_id)
        if window is None:
            raise AuditValidationError(
                f"ThumbnailArrival: unknown window {event.window_id!r}"
            )
        if event.thumbnail_id not in index.thumbnails:
            raise AuditValidationError(
                f"ThumbnailArrival: unknown thumbnail {event.thumbnail_id!r}"
            )
        if event.at < window.opened_at:
            raise AuditValidationError(
                f"ThumbnailArrival for {event.window_id}: at precedes window open"
            )
        if window.closed_at is not None and event.at >= window.closed_at:
            raise AuditValidationError(
                f"ThumbnailArrival for {event.window_id}: at is after window close"
            )
        if window.thumbnail_id is not None and event.at == window.opened_at:
            raise AuditValidationError(
                f"ThumbnailArrival for {event.window_id}: window already has a "
                "thumbnail at open time"
            )

    def _validate_redact(self, event: Redact, index: _Index) -> None:
        if event.thumbnail_id not in index.thumbnails:
            raise AuditValidationError(
                f"Redact: unknown thumbnail {event.thumbnail_id!r}"
            )
        replacement = index.thumbnails.get(event.redacted_id)
        if replacement is None:
            raise AuditValidationError(
                f"Redact: unknown replacement thumbnail {event.redacted_id!r}"
            )
        if not replacement.redacted:
            raise AuditValidationError(
                f"Redact: {event.redacted_id!r} is not marked redacted"
            )
        if replacement.redacted_from not in (None, event.thumbnail_id):
            raise AuditValidationError(
                f"Redact: {event.redacted_id!r} redacts a different thumbnail"
            )
        if event.redacted_id == event.thumbnail_id:
            raise AuditValidationError("Redact: replacement must differ from source")
        claims = [
            other
            for other in self.events
            if isinstance(other, Redact) and other.redacted_id == event.redacted_id
        ]
        if len(claims) > 1:
            raise AuditValidationError(
                f"Redact: replacement {event.redacted_id!r} is used more than once"
            )

    def _validate_rename(self, event: Rename, index: _Index) -> None:
        if event.thumbnail_id not in index.thumbnails:
            raise AuditValidationError(
                f"Rename: unknown thumbnail {event.thumbnail_id!r}"
            )
        _require_str(event.new_source, "Rename.new_source")

    def _validate_event_stream(self, index: _Index) -> None:
        locked = False
        bound_counts: dict[str, int] = {}
        classes: dict[str, set[str]] = {}
        for event in self.events:
            if isinstance(event, LockScreen):
                if locked:
                    raise AuditValidationError(
                        f"LockScreen at {event.at}: screen is already locked"
                    )
                locked = True
            elif isinstance(event, UnlockScreen):
                if not locked:
                    raise AuditValidationError(
                        f"UnlockScreen at {event.at}: screen is not locked"
                    )
                locked = False
            elif isinstance(event, ThumbnailArrival):
                window = index.windows[event.window_id]
                native = 1 if window.thumbnail_id is not None else 0
                bound = bound_counts.setdefault(event.window_id, native)
                if bound >= 1:
                    raise AuditValidationError(
                        f"window {event.window_id}: more than one thumbnail bound"
                    )
                if window.thumbnail_id == event.thumbnail_id:
                    raise AuditValidationError(
                        f"window {event.window_id}: arrival repeats its own "
                        "thumbnail"
                    )
                own_arrivals = classes.setdefault(event.window_id, set())
                if event.thumbnail_id in own_arrivals:
                    raise AuditValidationError(
                        f"window {event.window_id}: duplicate arrival of "
                        f"{event.thumbnail_id!r}"
                    )
                own_arrivals.add(event.thumbnail_id)
                bound_counts[event.window_id] = bound + 1

    def _resolve_tick_limit(self) -> None:
        finite: list[int] = []
        for session in self.sessions:
            finite.append(session.start)
            if session.end is not None:
                finite.append(session.end)
        for window in self.windows:
            finite.append(window.opened_at)
            if window.closed_at is not None:
                finite.append(window.closed_at)
        for entry in self.caches:
            finite.append(entry.added_at)
            if entry.evicted_at is not None:
                finite.append(entry.evicted_at)
        for grant in self.grants:
            finite.append(grant.granted_at)
            finite.append(grant.expires_at)
        finite.extend(event.at + 1 for event in self.events)
        default_limit = max(finite, default=1)

        if self.tick_limit is None:
            self.tick_limit = default_limit
        else:
            _require_int(self.tick_limit, "scenario.tick_limit", minimum=1)
        latest_known = max(finite, default=0)
        if self.tick_limit < latest_known:
            raise AuditValidationError(
                f"scenario.tick_limit={self.tick_limit} is below the latest "
                f"known endpoint {latest_known}"
            )

    # -- lookups --------------------------------------------------------

    @property
    def thumbnail_map(self) -> dict[str, Thumbnail]:
        return self._index.thumbnails

    @property
    def session_map(self) -> dict[str, Session]:
        return self._index.sessions

    @property
    def window_map(self) -> dict[str, Window]:
        return self._index.windows


# ---------------------------------------------------------------------------
# JSON parsing
# ---------------------------------------------------------------------------


def _enum(value: Any, allowed: set[str] | frozenset[str], where: str) -> str:
    if value not in allowed:
        raise ScenarioFormatError(
            f"{where}: expected one of {sorted(allowed)}, got {value!r}"
        )
    return value


def _read_int(raw: dict[str, Any], key: str, where: str, *, optional: bool = False) -> Any:
    if optional and key not in raw:
        return None
    if key not in raw:
        raise ScenarioFormatError(f"{where}: missing field {key!r}")
    value = raw[key]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ScenarioFormatError(f"{where}.{key}: expected an integer, got {value!r}")
    return value


def _read_str(raw: dict[str, Any], key: str, where: str, *, optional: bool = False) -> Any:
    if optional and key not in raw:
        return None
    if key not in raw:
        raise ScenarioFormatError(f"{where}: missing field {key!r}")
    value = raw[key]
    if not isinstance(value, str) or not value:
        raise ScenarioFormatError(f"{where}.{key}: expected a non-empty string")
    return value


def _mapping(raw: Any, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ScenarioFormatError(f"{where}: expected an object, got {type(raw).__name__}")
    return raw


def _sequence(raw: Any, where: str) -> list[Any]:
    if not isinstance(raw, list):
        raise ScenarioFormatError(f"{where}: expected an array, got {type(raw).__name__}")
    return raw


def _parse_event(raw: Any, where: str) -> Event:
    obj = _mapping(raw, where)
    kind = _read_str(obj, "type", where)
    at = _read_int(obj, "at", where)
    if kind == "thumbnail_arrival":
        return ThumbnailArrival(
            at=at,
            window_id=_read_str(obj, "window_id", where),
            thumbnail_id=_read_str(obj, "thumbnail_id", where),
        )
    if kind == "redact":
        return Redact(
            at=at,
            thumbnail_id=_read_str(obj, "thumbnail_id", where),
            redacted_id=_read_str(obj, "redacted_id", where),
        )
    if kind == "rename":
        return Rename(
            at=at,
            thumbnail_id=_read_str(obj, "thumbnail_id", where),
            new_source=_read_str(obj, "new_source", where),
        )
    if kind == "lock_screen":
        return LockScreen(at=at)
    if kind == "unlock_screen":
        return UnlockScreen(at=at)
    raise ScenarioFormatError(f"{where}.type: unknown event type {kind!r}")


def scenario_from_dict(raw: dict[str, Any]) -> Scenario:
    data = _mapping(raw, "scenario")
    where = "scenario"

    thumbnails = []
    for i, item in enumerate(_sequence(_field(data, "thumbnails", where), f"{where}.thumbnails")):
        obj = _mapping(item, f"thumbnails[{i}]")
        thumbnails.append(
            Thumbnail(
                thumbnail_id=_read_str(obj, "id", f"thumbnails[{i}]"),
                width=_read_int(obj, "width", f"thumbnails[{i}]"),
                height=_read_int(obj, "height", f"thumbnails[{i}]"),
                source=_read_str(obj, "source", f"thumbnails[{i}]"),
                sensitivity=_enum(
                    obj.get("sensitivity", "public"),
                    SENSITIVITIES,
                    f"thumbnails[{i}].sensitivity",
                ),
                redacted=bool(obj.get("redacted", False)),
                redacted_from=obj.get("redacted_from"),
            )
        )

    sessions = []
    for i, item in enumerate(_sequence(_field(data, "sessions", where), f"{where}.sessions")):
        obj = _mapping(item, f"sessions[{i}]")
        sessions.append(
            Session(
                session_id=_read_str(obj, "id", f"sessions[{i}]"),
                principal=_read_str(obj, "principal", f"sessions[{i}]"),
                start=_read_int(obj, "start", f"sessions[{i}]"),
                end=_read_int(obj, "end", f"sessions[{i}]", optional=True),
            )
        )

    windows = []
    for i, item in enumerate(_sequence(data.get("windows", []), f"{where}.windows")):
        obj = _mapping(item, f"windows[{i}]")
        windows.append(
            Window(
                window_id=_read_str(obj, "id", f"windows[{i}]"),
                session_id=_read_str(obj, "session_id", f"windows[{i}]"),
                opened_at=_read_int(obj, "opened_at", f"windows[{i}]"),
                closed_at=_read_int(obj, "closed_at", f"windows[{i}]", optional=True),
                thumbnail_id=obj.get("thumbnail_id"),
            )
        )

    caches = []
    for i, item in enumerate(_sequence(data.get("cache_entries", []), f"{where}.cache_entries")):
        obj = _mapping(item, f"cache_entries[{i}]")
        caches.append(
            CacheEntry(
                cache_id=_read_str(obj, "cache_id", f"cache_entries[{i}]"),
                entry_id=_read_str(obj, "entry_id", f"cache_entries[{i}]"),
                added_at=_read_int(obj, "added_at", f"cache_entries[{i}]"),
                window_id=obj.get("window_id"),
                thumbnail_id=obj.get("thumbnail_id"),
                evicted_at=_read_int(
                    obj, "evicted_at", f"cache_entries[{i}]", optional=True
                ),
                origin_session_id=obj.get("origin_session_id"),
            )
        )

    grants = []
    for i, item in enumerate(_sequence(data.get("grants", []), f"{where}.grants")):
        obj = _mapping(item, f"grants[{i}]")
        grants.append(
            Grant(
                thumbnail_id=_read_str(obj, "thumbnail_id", f"grants[{i}]"),
                session_id=_read_str(obj, "session_id", f"grants[{i}]"),
                granted_at=_read_int(obj, "granted_at", f"grants[{i}]"),
                expires_at=_read_int(obj, "expires_at", f"grants[{i}]"),
            )
        )

    events = [
        _parse_event(item, f"events[{i}]")
        for i, item in enumerate(_sequence(data.get("events", []), f"{where}.events"))
    ]

    tick_limit = data.get("tick_limit")
    if tick_limit is not None and (
        not isinstance(tick_limit, int) or isinstance(tick_limit, bool)
    ):
        raise ScenarioFormatError("scenario.tick_limit: expected an integer")

    return _build_scenario(
        name=_read_str(data, "name", where),
        thumbnails=thumbnails,
        sessions=sessions,
        windows=windows,
        caches=caches,
        grants=grants,
        events=events,
        tick_limit=tick_limit,
    )


def _build_scenario(**kwargs: Any) -> Scenario:
    try:
        return Scenario(**kwargs)
    except AuditValidationError as exc:
        raise ScenarioFormatError(f"invalid scenario: {exc}") from exc


def _field(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise ScenarioFormatError(f"{where}: missing field {key!r}")
    return data[key]


def load_scenario(path: str | Path) -> Scenario:
    """Read a JSON scenario from ``path``.

    Parsing errors and consistency violations are raised as
    :class:`ScenarioFormatError` / :class:`AuditValidationError`.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ScenarioFormatError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ScenarioFormatError(f"cannot parse {path}: {exc}") from exc
    try:
        return scenario_from_dict(raw)
    except ScenarioFormatError:
        raise
    except AuditValidationError as exc:
        raise ScenarioFormatError(f"invalid scenario {path.name}: {exc}") from exc
