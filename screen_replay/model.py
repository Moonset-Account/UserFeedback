"""Event vocabulary and mutable replay state model.

Records may be supplied as plain dictionaries (see :mod:`screen_replay.loader`)
or as the dataclasses defined here.  The vocabulary deliberately mirrors the
two sealed sources named in the task:

* browser lifecycle / tab records (Chromium-style page states);
* window-manager records (monitor layout, virtual desktops, stacking order).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from .geometry import Rect


class Lifecycle(enum.Enum):
    """Lifecycle states a document instance can occupy."""

    PRERENDER = "prerender"
    ACTIVE = "active"
    BFCACHE = "bfcache"
    DESTROYED = "destroyed"


# ---------------------------------------------------------------------------
# Event dataclasses.  ``seq`` is assigned by the engine and disambiguates
# events that share a timestamp.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    type: str
    time: float
    seq: int = -1
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Monitor:
    monitor_id: str
    rect: Rect


@dataclass
class WindowState:
    window_id: str
    rect: Rect | None
    opaque: bool
    desktop: int | None
    z_order: int


@dataclass
class TabState:
    tab_id: str
    window_id: str | None
    selected: bool


@dataclass
class DocumentState:
    document_id: str
    url: str
    tab_id: str
    lifecycle: Lifecycle
    created_at: float


@dataclass
class Gap:
    """An explicit hole in the sealed records."""

    start: float
    end: float
    reason: str = ""


# Canonical event-type catalogue and the names of their mandatory fields.
EVENT_TYPES: dict[str, tuple[str, ...]] = {
    "document_prerendered": ("document_id", "url", "tab_id"),
    "document_activated": ("document_id",),
    "document_entered_bfcache": ("document_id",),
    "document_restored_from_bfcache": ("document_id",),
    "document_destroyed": ("document_id",),
    "tab_selected": ("tab_id",),
    "tab_deselected": ("tab_id",),
    "tab_attached": ("tab_id", "window_id"),
    "tab_detached": ("tab_id",),
    "window_opened": ("window_id",),
    "window_closed": ("window_id",),
    "window_moved": ("window_id",),
    "window_raised": ("window_id",),
    "window_focused": ("window_id",),
    "window_opacity_changed": ("window_id",),
    "window_desktop_changed": ("window_id",),
    "desktop_switched": ("desktop",),
    "monitors_changed": (),
    "recording_gap": (),
}
