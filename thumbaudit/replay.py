"""Deterministic event replay over a validated :class:`Scenario`.

At every tick the replayer computes, for each surviving cache entry, which
thumbnail it resolves to, whether the active session can actually display it,
and whether that visibility crosses a session boundary (a leak).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .model import (
    CacheEntry,
    Grant,
    LockScreen,
    Redact,
    Rename,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
)
from .scenario import Scenario

HIDDEN_NO_SESSION = "no_active_session"
HIDDEN_SCREEN_LOCKED = "screen_locked"
HIDDEN_RESTRICTED = "restricted_no_grant"
HIDDEN_GRANT_EXPIRED = "grant_expired"
HIDDEN_NO_THUMBNAIL = "no_thumbnail"


@dataclass(frozen=True)
class CacheObservation:
    """What one cache entry shows at one tick."""

    tick: int
    cache_id: str
    entry_id: str
    origin_thumbnail_id: str | None
    thumbnail_id: str | None
    source: str | None
    redacted: bool
    visible: bool
    hidden_reason: str | None
    viewer_session_id: str | None
    provenance_session_id: str | None
    leak: bool


@dataclass(frozen=True)
class Leak:
    """A cache entry that stayed visible across a session boundary."""

    cache_id: str
    entry_id: str
    origin_thumbnail_id: str
    thumbnail_id: str
    provenance_session_id: str
    viewer_session_id: str
    first_tick: int
    ticks: tuple[int, ...]

    def to_dict(self) -> dict:
        return {
            "cache_id": self.cache_id,
            "entry_id": self.entry_id,
            "origin_thumbnail_id": self.origin_thumbnail_id,
            "thumbnail_id": self.thumbnail_id,
            "provenance_session_id": self.provenance_session_id,
            "viewer_session_id": self.viewer_session_id,
            "first_tick": self.first_tick,
            "ticks": list(self.ticks),
        }


@dataclass(frozen=True)
class ReplayResult:
    scenario: Scenario
    observations: tuple[CacheObservation, ...]
    leaks: tuple[Leak, ...]
    ticks: tuple[int, ...]

    def at(self, tick: int) -> tuple[CacheObservation, ...]:
        return tuple(o for o in self.observations if o.tick == tick)

    def entry_timeline(
        self, cache_id: str, entry_id: str
    ) -> tuple[CacheObservation, ...]:
        return tuple(
            o
            for o in self.observations
            if o.cache_id == cache_id and o.entry_id == entry_id
        )

    def visible_at(self, tick: int) -> tuple[str, ...]:
        """Visible thumbnail ids at ``tick``, sorted and de-duplicated."""
        return tuple(
            sorted({o.thumbnail_id for o in self.at(tick) if o.visible and o.thumbnail_id})
        )

    def visible_to_session(self, session_id: str) -> tuple[str, ...]:
        """Thumbnail ids ever visible to ``session_id``, sorted."""
        return tuple(
            sorted(
                {
                    o.thumbnail_id
                    for o in self.observations
                    if o.visible and o.viewer_session_id == session_id and o.thumbnail_id
                }
            )
        )

    def leaks_seen_by(self, session_id: str) -> tuple[Leak, ...]:
        """Leaks first exposed to ``session_id`` (a non-owner session)."""
        return tuple(leak for leak in self.leaks if leak.viewer_session_id == session_id)

    def leaks_from(self, session_id: str) -> tuple[Leak, ...]:
        """Leaks of thumbnails whose provenance session is ``session_id``."""
        return tuple(leak for leak in self.leaks if leak.provenance_session_id == session_id)

    def to_dict(self) -> dict:
        return {
            "scenario": self.scenario.name,
            "ticks": list(self.ticks),
            "thumbnails": [
                {
                    "thumbnail_id": t.thumbnail_id,
                    "width": t.width,
                    "height": t.height,
                    "source": t.source,
                    "sensitivity": t.sensitivity,
                    "redacted": t.redacted,
                }
                for t in sorted(self.scenario.thumbnails, key=lambda t: t.thumbnail_id)
            ],
            "leaks": [leak.to_dict() for leak in self.leaks],
            "observations": [
                {
                    "tick": o.tick,
                    "cache_id": o.cache_id,
                    "entry_id": o.entry_id,
                    "origin_thumbnail_id": o.origin_thumbnail_id,
                    "thumbnail_id": o.thumbnail_id,
                    "source": o.source,
                    "redacted": o.redacted,
                    "visible": o.visible,
                    "hidden_reason": o.hidden_reason,
                    "viewer_session_id": o.viewer_session_id,
                    "provenance_session_id": o.provenance_session_id,
                    "leak": o.leak,
                }
                for o in self.observations
            ],
        }


class _Replay:
    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.thumbnails: dict[str, Thumbnail] = scenario.thumbnail_map
        self.sessions: dict[str, Session] = scenario.session_map
        self.windows = scenario.window_map

        self.redactions: dict[str, tuple[int, str]] = {}
        for event in scenario.events:
            if isinstance(event, Redact):
                self.redactions[event.thumbnail_id] = (event.at, event.redacted_id)

        self.renames: dict[str, list[tuple[int, str]]] = {}
        for event in scenario.events:
            if isinstance(event, Rename):
                self.renames.setdefault(event.thumbnail_id, []).append(
                    (event.at, event.new_source)
                )

        self.arrivals: dict[str, list[tuple[int, str]]] = {}
        for event in scenario.events:
            if isinstance(event, ThumbnailArrival):
                self.arrivals.setdefault(event.window_id, []).append(
                    (event.at, event.thumbnail_id)
                )

        self.locks: dict[int, bool] = {}
        for event in scenario.events:
            if isinstance(event, LockScreen):
                self.locks[event.at] = True
            elif isinstance(event, UnlockScreen):
                self.locks[event.at] = False

        self.grants: dict[tuple[str, str], list[Grant]] = {}
        for grant in scenario.grants:
            self.grants.setdefault((grant.thumbnail_id, grant.session_id), []).append(
                grant
            )

        # Ordered ticks observed: 0..tick_limit inclusive.
        self.ticks = tuple(range(0, scenario.tick_limit + 1))

        # Window thumbnail state: native id plus arrivals applied over time.
        self._window_thumb: dict[str, str | None] = {
            w.window_id: w.thumbnail_id for w in scenario.windows
        }
        self._applied_arrivals: dict[str, int] = {w.window_id: 0 for w in scenario.windows}

    # -- state helpers --------------------------------------------------

    def _apply_events_until(self, tick: int) -> None:
        for window_id, arrivals in self.arrivals.items():
            applied = self._applied_arrivals[window_id]
            while applied < len(arrivals) and arrivals[applied][0] <= tick:
                self._window_thumb[window_id] = arrivals[applied][1]
                applied += 1
            self._applied_arrivals[window_id] = applied

    def _effective_thumb(self, origin: str, tick: int) -> str:
        redaction = self.redactions.get(origin)
        if redaction is not None and redaction[0] <= tick:
            return redaction[1]
        return origin

    def _source_at(self, effective_thumb_id: str, tick: int) -> str:
        """The effective thumbnail's declared path, plus renames of that id."""
        source = self.thumbnails[effective_thumb_id].source
        for at, new_source in sorted(self.renames.get(effective_thumb_id, [])):
            if at <= tick:
                source = new_source
        return source

    def _session_active(self, session: Session, tick: int) -> bool:
        if tick < session.start:
            return False
        return session.end is None or tick < session.end

    def _active_session(self, tick: int) -> Session | None:
        found = None
        for session in self.scenario.sessions:
            if self._session_active(session, tick):
                if found is not None:
                    raise AssertionError("validated sessions must not overlap")
                found = session
        return found

    def _screen_locked(self, tick: int) -> bool:
        locked = False
        for at in sorted(self.locks):
            if at <= tick:
                locked = self.locks[at]
        return locked

    def _grant_status(
        self, thumbnail_id: str, session: Session, tick: int
    ) -> str | None:
        """Return ``None`` if a live grant exists, else the hidden reason."""
        grants = self.grants.get((thumbnail_id, session.session_id), [])
        if any(g.granted_at <= tick < g.expires_at for g in grants):
            return None
        if any(g.expires_at <= tick for g in grants):
            return HIDDEN_GRANT_EXPIRED
        return HIDDEN_RESTRICTED

    def _resolve_entry(
        self, entry: CacheEntry, tick: int
    ) -> tuple[str | None, str | None]:
        """Return ``(origin_thumbnail_id, provenance_session_id)``."""
        if entry.window_id is not None:
            window = self.windows[entry.window_id]
            origin = self._window_thumb.get(entry.window_id)
            return origin, window.session_id
        return entry.thumbnail_id, entry.origin_session_id

    def _entry_alive(self, entry: CacheEntry, tick: int) -> bool:
        if tick < entry.added_at:
            return False
        return entry.evicted_at is None or tick < entry.evicted_at

    def _observe_entry(self, entry: CacheEntry, tick: int) -> CacheObservation:
        origin, provenance = self._resolve_entry(entry, tick)
        viewer = self._active_session(tick)
        viewer_id = viewer.session_id if viewer else None

        hidden: str | None = None
        thumbnail_id: str | None = None
        redacted = False
        source: str | None = None

        if origin is not None:
            thumbnail_id = self._effective_thumb(origin, tick)
            thumb = self.thumbnails[thumbnail_id]
            redacted = thumb.redacted
            # The source path follows the thumbnail currently on display.
            source = self._source_at(thumbnail_id, tick)

            if viewer is None:
                hidden = HIDDEN_NO_SESSION
            elif self._screen_locked(tick):
                hidden = HIDDEN_SCREEN_LOCKED
            elif thumb.sensitivity == "restricted":
                hidden = self._grant_status(thumbnail_id, viewer, tick)
        else:
            hidden = HIDDEN_NO_THUMBNAIL

        visible = hidden is None
        # A de-sensitised replacement is publishable to any session, so it can
        # never constitute a leak; a live grant likewise only covers the
        # session it names.
        leak = (
            visible
            and not redacted
            and provenance is not None
            and viewer_id != provenance
        )
        return CacheObservation(
            tick=tick,
            cache_id=entry.cache_id,
            entry_id=entry.entry_id,
            origin_thumbnail_id=origin,
            thumbnail_id=thumbnail_id,
            source=source,
            redacted=redacted,
            visible=visible,
            hidden_reason=hidden,
            viewer_session_id=viewer_id,
            provenance_session_id=provenance,
            leak=leak,
        )

    # -- driver ---------------------------------------------------------

    def run(self) -> ReplayResult:
        observations: list[CacheObservation] = []
        for tick in self.ticks:
            self._apply_events_until(tick)
            for entry in self.scenario.caches:
                if not self._entry_alive(entry, tick):
                    continue
                observations.append(self._observe_entry(entry, tick))
        leaks = _aggregate(observations)
        return ReplayResult(
            scenario=self.scenario,
            observations=tuple(observations),
            leaks=leaks,
            ticks=self.ticks,
        )


def _aggregate(observations: Iterable[CacheObservation]) -> tuple[Leak, ...]:
    grouped: dict[tuple[str, str, str], list[CacheObservation]] = {}
    for obs in observations:
        if obs.leak:
            assert obs.viewer_session_id is not None
            grouped.setdefault(
                (obs.cache_id, obs.entry_id, obs.viewer_session_id), []
            ).append(obs)
    leaks = []
    for (cache_id, entry_id, viewer), items in grouped.items():
        items.sort(key=lambda o: o.tick)
        first = items[0]
        assert first.origin_thumbnail_id is not None
        assert first.thumbnail_id is not None
        assert first.provenance_session_id is not None
        leaks.append(
            Leak(
                cache_id=cache_id,
                entry_id=entry_id,
                origin_thumbnail_id=first.origin_thumbnail_id,
                thumbnail_id=first.thumbnail_id,
                provenance_session_id=first.provenance_session_id,
                viewer_session_id=viewer,
                first_tick=first.tick,
                ticks=tuple(o.tick for o in items),
            )
        )
    leaks.sort(key=lambda l: (l.first_tick, l.cache_id, l.entry_id, l.viewer_session_id))
    return tuple(leaks)


def replay(scenario: Scenario) -> ReplayResult:
    """Replay ``scenario`` and return all cache observations and leaks."""
    return _Replay(scenario).run()
