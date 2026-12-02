"""Loading and validation of sealed browser/window records.

Two record shapes are accepted:

* :class:`Recording` – an initial snapshot plus an ordered event list;
* a plain mapping with the same structure (directly ``json.load``-able).

Only structural validation is performed here.  Consistency rules that need
state (unknown ids, conflicting lifecycles, events inside a gap, ...) are
enforced by :class:`screen_replay.engine.ReplayEngine`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Sequence

from .geometry import Rect, ReplayError
from .model import EVENT_TYPES, Event, Lifecycle


@dataclass(frozen=True)
class Recording:
    """Sealed input: a point-in-time snapshot followed by event records."""

    snapshot: dict[str, Any]
    events: tuple[Event, ...]


def _require(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise ReplayError(f"{where}: missing required field {key!r}")
    return data[key]


def _coerce_float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReplayError(f"{where}: timestamp must be a number, got {value!r}")
    return float(value)


def _validate_event(raw: Any, index: int) -> Event:
    where = f"event[{index}]"
    if not isinstance(raw, dict):
        raise ReplayError(f"{where} must be an object")
    etype = _require(raw, "type", where)
    if not isinstance(etype, str):
        raise ReplayError(f"{where}: type must be a string")
    if etype not in EVENT_TYPES:
        raise ReplayError(f"{where}: unknown event type {etype!r}")
    time = _coerce_float(_require(raw, "time", where), where)

    data: dict[str, Any] = {}
    for field_name in EVENT_TYPES[etype]:
        data[field_name] = _require(raw, field_name, f"{where} ({etype})")

    # Optional, type-specific payloads.
    if etype in ("window_moved", "window_opened") and "rect" in raw:
        data["rect"] = Rect.from_dict(raw["rect"])
    if etype == "monitors_changed" and "monitors" in raw:
        monitors = raw["monitors"]
        if not isinstance(monitors, list):
            raise ReplayError(f"{where}: monitors must be a list")
        data["monitors"] = [
            {
                "monitor_id": _require(m, "monitor_id", f"{where}.monitors[]"),
                "rect": Rect.from_dict(_require(m, "rect", f"{where}.monitors[]")),
            }
            for m in monitors
        ]
    if etype == "recording_gap":
        data["end"] = _coerce_float(_require(raw, "end", where), where)
        if data["end"] < time:
            raise ReplayError(f"{where}: gap end precedes gap start")
        data["reason"] = raw.get("reason", "")
    if etype == "window_opacity_changed":
        opaque = _require(raw, "opaque", f"{where} ({etype})")
        if not isinstance(opaque, bool):
            raise ReplayError(f"{where}: opaque must be a boolean")
        data["opaque"] = opaque
    if etype == "window_desktop_changed":
        data["desktop"] = _require(raw, "desktop", f"{where} ({etype})")
    if etype == "desktop_switched":
        data["desktop"] = _require(raw, "desktop", f"{where} ({etype})")
    return Event(type=etype, time=time, data=data)


def _validate_snapshot(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReplayError("snapshot must be an object")

    if "time" not in raw:
        raise ReplayError("snapshot: missing required field 'time'")
    if isinstance(raw["time"], bool) or not isinstance(
        raw["time"], (int, float)
    ):
        raise ReplayError("snapshot.time must be a number")
    snapshot_time = float(raw["time"])

    monitors_raw = _require(raw, "monitors", "snapshot")
    if not isinstance(monitors_raw, list) or not monitors_raw:
        raise ReplayError("snapshot.monitors must be a non-empty list")
    monitors = []
    for m in monitors_raw:
        monitors.append(
            {
                "monitor_id": _require(m, "monitor_id", "snapshot.monitors[]"),
                "rect": Rect.from_dict(_require(m, "rect", "snapshot.monitors[]")),
            }
        )

    if "current_desktop" not in raw:
        raise ReplayError("snapshot: missing required field 'current_desktop'")
    desktop = raw["current_desktop"]
    if not isinstance(desktop, int) or isinstance(desktop, bool):
        raise ReplayError("snapshot.current_desktop must be an integer")

    windows_raw = _require(raw, "windows", "snapshot")
    if not isinstance(windows_raw, list):
        raise ReplayError("snapshot.windows must be a list")
    windows = []
    for w in windows_raw:
        where = "snapshot.windows[]"
        rect_raw = w.get("rect")
        windows.append(
            {
                "window_id": _require(w, "window_id", where),
                "rect": None if rect_raw is None else Rect.from_dict(rect_raw),
                "opaque": bool(w.get("opaque", True)),
                "desktop": _require(w, "desktop", where),
                "z_order": _require(w, "z_order", where),
            }
        )

    tabs_raw = _require(raw, "tabs", "snapshot")
    if not isinstance(tabs_raw, list):
        raise ReplayError("snapshot.tabs must be a list")
    tabs = []
    for t in tabs_raw:
        tabs.append(
            {
                "tab_id": _require(t, "tab_id", "snapshot.tabs[]"),
                "window_id": _require(t, "window_id", "snapshot.tabs[]"),
                "selected": bool(t.get("selected", False)),
            }
        )

    docs_raw = _require(raw, "documents", "snapshot")
    if not isinstance(docs_raw, list):
        raise ReplayError("snapshot.documents must be a list")
    documents = []
    for d in docs_raw:
        where = "snapshot.documents[]"
        lifecycle = _require(d, "lifecycle", where)
        try:
            Lifecycle(lifecycle)
        except ValueError as exc:
            raise ReplayError(f"{where}: invalid lifecycle {lifecycle!r}") from exc
        documents.append(
            {
                "document_id": _require(d, "document_id", where),
                "url": _require(d, "url", where),
                "tab_id": _require(d, "tab_id", where),
                "lifecycle": lifecycle,
            }
        )

    return {
        "time": snapshot_time,
        "monitors": monitors,
        "current_desktop": desktop,
        "windows": windows,
        "tabs": tabs,
        "documents": documents,
    }


def load_records(raw: dict[str, Any] | str | bytes) -> Recording:
    """Validate raw records (mapping or JSON text) into a :class:`Recording`."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ReplayError(f"invalid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ReplayError("top-level record must be an object")
    snapshot = _validate_snapshot(raw.get("snapshot", {}))
    events_raw = raw.get("events", [])
    if not isinstance(events_raw, list):
        raise ReplayError("events must be a list")
    events = tuple(_validate_event(e, i) for i, e in enumerate(events_raw))
    return Recording(snapshot=snapshot, events=events)


def build_recording(
    snapshot: dict[str, Any], events: Sequence[Event | dict[str, Any]]
) -> Recording:
    """Construct a :class:`Recording` from in-memory data.

    Dict events are validated exactly like loaded records; existing
    :class:`Event` objects are passed through.
    """
    validated = tuple(
        e if isinstance(e, Event) else _validate_event(e, i)
        for i, e in enumerate(events)
    )
    return Recording(snapshot=_validate_snapshot(snapshot), events=validated)
