"""Immutable input model for a synthetic shared-workstation scenario.

Time is modelled as non-negative integer ticks.  All lifetime intervals are
half-open: ``[start, end)``, ``[added_at, evicted_at)`` and
``[granted_at, expires_at)``.  Windows own a session, thumbnails own a source
path plus dimensions, and cache entries (task switcher / recent files) own
their own lifetime independent of the window that produced them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

SENSITIVITIES = frozenset({"public", "restricted"})


@dataclass(frozen=True)
class Thumbnail:
    """A cached preview image and its provenance.

    ``sensitivity="restricted"`` means the image is only displayable while an
    active :class:`Grant` exists for the viewing session.  ``redacted=True``
    marks a de-sensitised replacement; it must be publicly displayable.
    """

    thumbnail_id: str
    width: int
    height: int
    source: str
    sensitivity: str = "public"
    redacted: bool = False
    redacted_from: str | None = None


@dataclass(frozen=True)
class Session:
    """A login session for one identity.  Lifetime is ``[start, end)``."""

    session_id: str
    principal: str
    start: int
    end: int | None = None


@dataclass(frozen=True)
class Window:
    """One window instance, owning a session and optionally a thumbnail."""

    window_id: str
    session_id: str
    opened_at: int
    closed_at: int | None = None
    thumbnail_id: str | None = None


@dataclass(frozen=True)
class CacheEntry:
    """A cached reference held by a task switcher or recent-files surface.

    The entry resolves its thumbnail either explicitly (``thumbnail_id``) or
    through the current binding of ``window_id``.  A window-bound entry with no
    window thumbnail yet stays dormant until a late :class:`ThumbnailArrival`.
    Closing the window never evicts the entry; only ``evicted_at`` does.
    """

    cache_id: str
    entry_id: str
    added_at: int
    window_id: str | None = None
    thumbnail_id: str | None = None
    evicted_at: int | None = None
    origin_session_id: str | None = None


@dataclass(frozen=True)
class Grant:
    """Time-bounded permission to display a thumbnail in one session."""

    thumbnail_id: str
    session_id: str
    granted_at: int
    expires_at: int


@dataclass(frozen=True)
class ThumbnailArrival:
    """A thumbnail is bound to an already-open window at ``at`` (late arrival)."""

    at: int
    window_id: str
    thumbnail_id: str


@dataclass(frozen=True)
class Redact:
    """Every cache reference to ``thumbnail_id`` switches to ``redacted_id``."""

    at: int
    thumbnail_id: str
    redacted_id: str


@dataclass(frozen=True)
class Rename:
    """The backing file for ``thumbnail_id`` is renamed at ``at``."""

    at: int
    thumbnail_id: str
    new_source: str


@dataclass(frozen=True)
class LockScreen:
    """The shared workstation screen locks at ``at``."""

    at: int


@dataclass(frozen=True)
class UnlockScreen:
    """The screen unlocks at ``at``."""

    at: int


Event = Union[
    ThumbnailArrival,
    Redact,
    Rename,
    LockScreen,
    UnlockScreen,
]

EVENT_TYPES = (
    ThumbnailArrival,
    Redact,
    Rename,
    LockScreen,
    UnlockScreen,
)
