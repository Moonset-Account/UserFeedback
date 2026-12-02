"""Replay engine.

The engine replays the sealed records in order while maintaining window,
tab and document state.  Between two consecutive events the state is
constant, so the timeline is divided into *frames*.  Frames are split
further wherever an explicit ``recording_gap`` falls; gap portions are
evaluated conservatively as undeterminable for every document that existed
at that moment.

For every document, frame portions are classified as:

* visible with a provable integer pixel area;
* provably invisible (prerender, bfcache, deselected, other desktop, fully
  covered/off-screen, destroyed);
* undeterminable (recording gap, missing window geometry, dangling tab).

Visible frame portions are then merged into maximal continuous visible
segments with per-area sub-intervals and source-event attribution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .geometry import Rect, ReplayError, visible_area
from .loader import Recording
from .model import (
    DocumentState,
    Event,
    Gap,
    Lifecycle,
    Monitor,
    TabState,
    WindowState,
)


# ---------------------------------------------------------------------------
# Report types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AreaInterval:
    """A time range inside a visible segment during which area is constant.

    An open-ended interval (``end is None``) means the area stays in force
    until the end of the sealed record; its duration is then unknown too.
    """

    start: float
    end: Optional[float]
    area_px: int
    sources: tuple[str, ...]

    @property
    def duration(self) -> Optional[float]:
        return None if self.end is None else self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": self.duration,
            "area_px": self.area_px,
            "sources": list(self.sources),
        }


@dataclass(frozen=True)
class VisibleSegment:
    """A maximal continuous interval during which pixels are provably shown."""

    start: float
    end: Optional[float]
    start_event: str
    end_reason: Optional[str]
    end_event: Optional[str]
    area_intervals: tuple[AreaInterval, ...]
    visible_pixel_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": None if self.end is None else self.end - self.start,
            "start_event": self.start_event,
            "end_reason": self.end_reason,
            "end_event": self.end_event,
            "visible_pixel_seconds": self.visible_pixel_seconds,
            "area_intervals": [a.to_dict() for a in self.area_intervals],
        }


@dataclass(frozen=True)
class UndeterminableInterval:
    """An interval where visibility cannot be proven or disproven."""

    start: float
    end: Optional[float]
    reason: str
    sources: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": None if self.end is None else (self.end - self.start),
            "reason": self.reason,
            "sources": list(self.sources),
        }


@dataclass(frozen=True)
class InvisibleInterval:
    """An interval with a provable visible area of zero pixels."""

    start: float
    end: Optional[float]
    reason: str
    sources: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": None if self.end is None else (self.end - self.start),
            "reason": self.reason,
            "sources": list(self.sources),
        }


@dataclass(frozen=True)
class LifecycleTransition:
    time: float
    from_state: Optional[str]
    to_state: str
    event: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "from": self.from_state,
            "to": self.to_state,
            "event": self.event,
        }


@dataclass
class DocumentReport:
    document_id: str
    url: str
    created_at: float
    destroyed_at: Optional[float]
    lifecycle: str
    lifecycle_events: list[LifecycleTransition] = field(default_factory=list)
    visible_segments: list[VisibleSegment] = field(default_factory=list)
    undeterminable_intervals: list[UndeterminableInterval] = field(default_factory=list)
    invisible_intervals: list[InvisibleInterval] = field(default_factory=list)
    total_visible_pixel_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "url": self.url,
            "created_at": self.created_at,
            "destroyed_at": self.destroyed_at,
            "lifecycle": self.lifecycle,
            "total_visible_pixel_seconds": self.total_visible_pixel_seconds,
            "lifecycle_events": [e.to_dict() for e in self.lifecycle_events],
            "visible_segments": [s.to_dict() for s in self.visible_segments],
            "undeterminable_intervals": [
                i.to_dict() for i in self.undeterminable_intervals
            ],
            "invisible_intervals": [i.to_dict() for i in self.invisible_intervals],
        }


@dataclass
class ReplayResult:
    documents: dict[str, DocumentReport]
    events: tuple[Event, ...]
    gaps: tuple[Gap, ...]
    log_start: float
    log_end: float
    open_ended: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "log_start": self.log_start,
            "log_end": self.log_end,
            "open_ended": self.open_ended,
            "gaps": [
                {"start": g.start, "end": g.end, "reason": g.reason} for g in self.gaps
            ],
            "documents": {
                doc_id: report.to_dict()
                for doc_id, report in sorted(self.documents.items())
            },
            "events": [
                {"seq": e.seq, "time": e.time, "type": e.type} for e in self.events
            ],
        }


# ---------------------------------------------------------------------------
# Internal pieces
# ---------------------------------------------------------------------------

# kind: "visible" | "invisible" | "unknown"
@dataclass
class _Piece:
    start: float
    end: float
    kind: str
    area: Optional[int]
    reason: str
    source: str
    open_ended: bool = False


# Reasons carried by pieces, mapped to human-readable segment end reasons.
_END_REASON = {
    "recording_gap": "undeterminable_recording_gap",
    "tab_not_attached": "undeterminable_tab_not_attached",
    "window_missing": "undeterminable_window_missing",
    "window_rect_missing": "undeterminable_window_rect_missing",
    "no_monitors": "undeterminable_no_monitors",
    "zero_visible_area": "occluded_or_offscreen",
    "tab_not_selected": "tab_not_selected",
    "other_virtual_desktop": "other_virtual_desktop",
    "prerender": "prerender",
    "bfcache": "entered_bfcache",
    "document_destroyed": "document_destroyed",
}


class ReplayEngine:
    """Stateful replay of a sealed :class:`Recording`."""

    def __init__(self, recording: Recording) -> None:
        self.recording = recording
        self.t0 = self._snapshot_time(recording)

        # Mutable state
        self.monitors: dict[str, Monitor] = {}
        self.windows: dict[str, WindowState] = {}
        self.tabs: dict[str, TabState] = {}
        self.documents: dict[str, DocumentState] = {}
        self.current_desktop: int = 0
        self.lifecycle_log: dict[str, list[LifecycleTransition]] = {}

        self.gaps: list[Gap] = []
        self._pieces: dict[str, list[_Piece]] = {}
        self._ordered_events: tuple[Event, ...] = ()

    # -- setup -------------------------------------------------------------

    @staticmethod
    def _snapshot_time(recording: Recording) -> float:
        t = recording.snapshot.get("time")
        if t is None:
            raise ReplayError("snapshot: missing required field 'time'")
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            raise ReplayError("snapshot.time must be a number")
        return float(t)

    def _event_label(self, event: Event) -> str:
        return f"#{event.seq} {event.type}@{event.time}"

    def _apply_snapshot(self) -> None:
        snap = self.recording.snapshot
        self.current_desktop = snap["current_desktop"]
        self.monitors = {
            m["monitor_id"]: Monitor(monitor_id=m["monitor_id"], rect=m["rect"])
            for m in snap["monitors"]
        }
        self.windows = {
            w["window_id"]: WindowState(
                window_id=w["window_id"],
                rect=w["rect"],
                opaque=w["opaque"],
                desktop=w["desktop"],
                z_order=w["z_order"],
            )
            for w in snap["windows"]
        }
        self.tabs = {
            t["tab_id"]: TabState(
                tab_id=t["tab_id"],
                window_id=t["window_id"],
                selected=t["selected"],
            )
            for t in snap["tabs"]
        }
        for t in self.tabs.values():
            if t.window_id is not None and t.window_id not in self.windows:
                raise ReplayError(
                    f"snapshot tab {t.tab_id!r} references unknown window "
                    f"{t.window_id!r}"
                )
        for d in snap["documents"]:
            if d["tab_id"] not in self.tabs:
                raise ReplayError(
                    f"snapshot document {d['document_id']!r} references unknown "
                    f"tab {d['tab_id']!r}"
                )
            if d["document_id"] in self.documents:
                raise ReplayError(
                    f"duplicate document_id {d['document_id']!r} in snapshot"
                )
            state = Lifecycle(d["lifecycle"])
            self.documents[d["document_id"]] = DocumentState(
                document_id=d["document_id"],
                url=d["url"],
                tab_id=d["tab_id"],
                lifecycle=state,
                created_at=self.t0,
            )
            self.lifecycle_log.setdefault(d["document_id"], []).append(
                LifecycleTransition(
                    time=self.t0,
                    from_state=None,
                    to_state=state.value,
                    event=f"snapshot@{self.t0}",
                )
            )
        self._pieces = {doc_id: [] for doc_id in self.documents}

    def _prepare_events(self) -> None:
        ordered = sorted(enumerate(self.recording.events), key=lambda pair: pair[1].time)
        events: list[Event] = []
        gaps: list[Gap] = []
        last_time = self.t0
        for seq, (_, event) in enumerate(ordered):
            if event.time < last_time:
                raise ReplayError(
                    f"event {event.type!r} at t={event.time} precedes t={last_time}"
                )
            ordered_event = Event(
                type=event.type, time=event.time, seq=seq, data=event.data
            )
            events.append(ordered_event)
            if ordered_event.type == "recording_gap":
                gap = Gap(
                    start=ordered_event.time,
                    end=float(ordered_event.data["end"]),
                    reason=str(ordered_event.data.get("reason", "")),
                )
                if gaps and gap.start < gaps[-1].end:
                    raise ReplayError("recording_gap intervals must not overlap")
                gaps.append(gap)
            last_time = event.time
        self._ordered_events = tuple(events)
        self.gaps = gaps

        # Any event whose timestamp lies inside a gap breaks the sealed
        # promise that nothing was recorded during the hole.
        for event in events:
            if event.type == "recording_gap":
                continue
            for gap in gaps:
                if gap.start < event.time < gap.end:
                    raise ReplayError(
                        f"event {event.type!r} at t={event.time} falls inside "
                        f"recording gap [{gap.start}, {gap.end})"
                    )

    # -- state lookups -----------------------------------------------------

    def _window(self, window_id: str) -> WindowState:
        win = self.windows.get(window_id)
        if win is None:
            raise ReplayError(f"unknown window_id {window_id!r}")
        return win

    def _tab(self, tab_id: str) -> TabState:
        tab = self.tabs.get(tab_id)
        if tab is None:
            raise ReplayError(f"unknown tab_id {tab_id!r}")
        return tab

    def _document(self, document_id: str) -> DocumentState:
        doc = self.documents.get(document_id)
        if doc is None:
            raise ReplayError(f"unknown document_id {document_id!r}")
        return doc

    def _transition(
        self, doc: DocumentState, new_state: Lifecycle, label: str, time: float
    ) -> None:
        self.lifecycle_log.setdefault(doc.document_id, []).append(
            LifecycleTransition(
                time=time,
                from_state=doc.lifecycle.value,
                to_state=new_state.value,
                event=label,
            )
        )
        doc.lifecycle = new_state

    # -- event application -------------------------------------------------

    def _apply(self, event: Event) -> None:
        handler = getattr(self, f"_on_{event.type}", None)
        if handler is None:  # pragma: no cover - catalogue is exhaustive
            raise ReplayError(f"no handler for event type {event.type!r}")
        handler(event)

    def _on_document_prerendered(self, event: Event) -> None:
        doc_id = event.data["document_id"]
        if doc_id in self.documents:
            raise ReplayError(f"document {doc_id!r} already exists")
        tab_id = event.data["tab_id"]
        if tab_id not in self.tabs:
            # A prerender may be sealed before its first tab attachment.
            self.tabs[tab_id] = TabState(
                tab_id=tab_id, window_id=None, selected=False
            )
        doc = DocumentState(
            document_id=doc_id,
            url=event.data["url"],
            tab_id=tab_id,
            lifecycle=Lifecycle.PRERENDER,
            created_at=event.time,
        )
        self.documents[doc_id] = doc
        self._pieces.setdefault(doc_id, [])
        self._transition(doc, Lifecycle.PRERENDER, self._event_label(event), event.time)

    def _on_document_activated(self, event: Event) -> None:
        doc = self._document(event.data["document_id"])
        if doc.lifecycle == Lifecycle.DESTROYED:
            raise ReplayError(f"document {doc.document_id!r} was already destroyed")
        self._transition(doc, Lifecycle.ACTIVE, self._event_label(event), event.time)

    def _on_document_entered_bfcache(self, event: Event) -> None:
        doc = self._document(event.data["document_id"])
        if doc.lifecycle != Lifecycle.ACTIVE:
            raise ReplayError(
                f"document {doc.document_id!r} cannot enter bfcache from "
                f"state {doc.lifecycle.value!r}"
            )
        self._transition(doc, Lifecycle.BFCACHE, self._event_label(event), event.time)

    def _on_document_restored_from_bfcache(self, event: Event) -> None:
        doc = self._document(event.data["document_id"])
        if doc.lifecycle != Lifecycle.BFCACHE:
            raise ReplayError(
                f"document {doc.document_id!r} cannot restore from bfcache in "
                f"state {doc.lifecycle.value!r}"
            )
        self._transition(doc, Lifecycle.ACTIVE, self._event_label(event), event.time)

    def _on_document_destroyed(self, event: Event) -> None:
        doc = self._document(event.data["document_id"])
        if doc.lifecycle == Lifecycle.DESTROYED:
            raise ReplayError(f"document {doc.document_id!r} already destroyed")
        self._transition(doc, Lifecycle.DESTROYED, self._event_label(event), event.time)

    def _on_tab_selected(self, event: Event) -> None:
        tab = self._tab(event.data["tab_id"])
        tab.selected = True
        if tab.window_id is not None:
            for other in self.tabs.values():
                if (
                    other is not tab
                    and other.window_id == tab.window_id
                    and other.selected
                ):
                    other.selected = False

    def _on_tab_deselected(self, event: Event) -> None:
        self._tab(event.data["tab_id"]).selected = False

    def _on_tab_attached(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        tab_id = event.data["tab_id"]
        tab = self.tabs.get(tab_id)
        if tab is None:
            tab = TabState(tab_id=tab_id, window_id=window.window_id, selected=False)
            self.tabs[tab_id] = tab
        else:
            tab.window_id = window.window_id

    def _on_tab_detached(self, event: Event) -> None:
        self._tab(event.data["tab_id"]).window_id = None

    def _on_window_opened(self, event: Event) -> None:
        window_id = event.data["window_id"]
        if window_id in self.windows:
            raise ReplayError(f"window {window_id!r} already exists")
        z = max((w.z_order for w in self.windows.values()), default=-1) + 1
        self.windows[window_id] = WindowState(
            window_id=window_id,
            rect=event.data.get("rect"),
            opaque=True,
            desktop=self.current_desktop,
            z_order=z,
        )

    def _on_window_closed(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        for tab in self.tabs.values():
            if tab.window_id == window.window_id:
                # A tab whose window vanishes cannot be shown until it is
                # attached again; keep the record chain explicit.
                tab.window_id = None
        del self.windows[window.window_id]

    def _on_window_moved(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        rect = event.data.get("rect")
        if rect is None:
            raise ReplayError("window_moved event requires a rect")
        window.rect = rect

    def _on_window_raised(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        top = max((w.z_order for w in self.windows.values()), default=0)
        window.z_order = top + 1

    _on_window_focused = _on_window_raised

    def _on_window_opacity_changed(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        window.opaque = bool(event.data["opaque"])

    def _on_window_desktop_changed(self, event: Event) -> None:
        window = self._window(event.data["window_id"])
        window.desktop = event.data["desktop"]

    def _on_desktop_switched(self, event: Event) -> None:
        desktop = event.data["desktop"]
        if not isinstance(desktop, int) or isinstance(desktop, bool):
            raise ReplayError("desktop_switched: desktop must be an integer")
        self.current_desktop = desktop

    def _on_monitors_changed(self, event: Event) -> None:
        monitors = event.data.get("monitors")
        if not monitors:
            raise ReplayError("monitors_changed requires a non-empty monitors list")
        self.monitors = {
            m["monitor_id"]: Monitor(monitor_id=m["monitor_id"], rect=m["rect"])
            for m in monitors
        }

    def _on_recording_gap(self, event: Event) -> None:
        # Gaps are structural; state changes are driven through frame cuts.
        return None

    # -- frame / piece generation -----------------------------------------

    def _classify(
        self, doc: DocumentState, start: float, end: float, source: str
    ) -> _Piece:
        if doc.lifecycle == Lifecycle.DESTROYED:
            return _Piece(start, end, "invisible", 0, "document_destroyed", source)
        if doc.lifecycle == Lifecycle.PRERENDER:
            return _Piece(start, end, "invisible", 0, "prerender", source)
        if doc.lifecycle == Lifecycle.BFCACHE:
            return _Piece(start, end, "invisible", 0, "bfcache", source)

        tab = self.tabs.get(doc.tab_id)
        if tab is None or tab.window_id is None:
            return _Piece(start, end, "unknown", None, "tab_not_attached", source)
        window = self.windows.get(tab.window_id)
        if window is None:
            return _Piece(start, end, "unknown", None, "window_missing", source)
        if not tab.selected:
            return _Piece(start, end, "invisible", 0, "tab_not_selected", source)
        if window.desktop != self.current_desktop:
            return _Piece(
                start, end, "invisible", 0, "other_virtual_desktop", source
            )
        if window.rect is None:
            return _Piece(
                start, end, "unknown", None, "window_rect_missing", source
            )
        if not self.monitors:
            return _Piece(start, end, "unknown", None, "no_monitors", source)

        occluders = [
            w.rect
            for w in self.windows.values()
            if w.window_id != window.window_id
            and w.opaque
            and w.desktop == self.current_desktop
            and w.z_order > window.z_order
            and w.rect is not None
        ]
        area = visible_area(
            window.rect,
            [m.rect for m in self.monitors.values()],
            occluders,
        )
        if area == 0:
            return _Piece(start, end, "invisible", 0, "zero_visible_area", source)
        return _Piece(start, end, "visible", area, "visible", source)

    def _cut_frame(
        self,
        frame_start: float,
        frame_end: float,
        source: str,
        tail_open: bool = False,
    ) -> None:
        """Evaluate the state over ``[frame_start, frame_end)``.

        The frame is partitioned at the edges of any overlapping recording
        gaps.  Known portions go through :meth:`_emit_known`; gap portions go
        through :meth:`_emit_gap` and are undeterminable.
        """
        if frame_end < frame_start:
            return
        cursor = frame_start
        for gap in self.gaps:
            overlap_start = max(cursor, gap.start)
            overlap_end = min(frame_end, gap.end)
            if overlap_end <= overlap_start:
                continue
            if overlap_start > cursor:
                self._emit_known(cursor, overlap_start, source, False)
            self._emit_gap(overlap_start, overlap_end, gap)
            cursor = overlap_end
            if cursor >= frame_end:
                break

        if frame_end > cursor:
            self._emit_known(cursor, frame_end, source, tail_open)
        elif tail_open:
            # Zero-length open-ended tail carrying the final state.  This
            # also applies when the tail starts exactly on a gap boundary:
            # the gap itself is already over, so the current state is known.
            self._emit_known(frame_end, frame_end, source, True)

    def _emit_known(
        self, start: float, end: float, source: str, open_ended: bool = False
    ) -> None:
        if end < start:
            return
        for doc_id, doc in self.documents.items():
            if doc.created_at > end:
                continue
            piece = self._classify(doc, start, end, source)
            piece.open_ended = open_ended
            self._pieces[doc_id].append(piece)

    def _emit_gap(self, start: float, end: float, gap: Gap) -> None:
        if end <= start:
            return
        label = f"recording_gap[{gap.start},{gap.end})"
        if gap.reason:
            label = f"{label} reason={gap.reason!r}"
        for doc_id, doc in self.documents.items():
            # Only documents already alive when the hole opens are affected.
            if doc.created_at <= start and doc.lifecycle != Lifecycle.DESTROYED:
                self._pieces[doc_id].append(
                    _Piece(start, end, "unknown", None, "recording_gap", label)
                )

    def run(self) -> ReplayResult:
        """Replay all records and build per-document reports."""
        self._apply_snapshot()
        self._prepare_events()

        frame_start = self.t0
        log_end = self.t0
        tail_source = f"snapshot@{self.t0}"
        for event in self._ordered_events:
            if event.time > frame_start:
                self._cut_frame(frame_start, event.time, self._frame_source(event))
            self._apply(event)
            frame_start = event.time
            tail_source = self._event_label(event)
            log_end = max(log_end, event.time)

        # A trailing gap (one whose end is strictly after the final event)
        # explicitly closes the sealed timeline at its end.  Without one, the
        # last observed state remains in force and the timeline is open-ended
        # (reports carry ``end=None``).
        last_event_time = (
            self._ordered_events[-1].time if self._ordered_events else self.t0
        )
        trailing_gap_end = None
        for gap in self.gaps:
            if gap.start >= last_event_time and gap.end > last_event_time:
                trailing_gap_end = max(
                    trailing_gap_end if trailing_gap_end is not None else gap.end,
                    gap.end,
                )
        if trailing_gap_end is not None:
            log_end = trailing_gap_end
            open_ended = False
        else:
            open_ended = True

        # Tail frame after the final event (covers a trailing gap or the
        # open-ended final state, which may be a zero-length marker).
        if log_end > frame_start or open_ended:
            self._cut_frame(
                frame_start, log_end, tail_source, tail_open=open_ended
            )

        return self._build_reports(log_end, open_ended)

    def _frame_source(self, event: Event) -> str:
        # A frame [a, b) holds the state produced by everything up to a, so
        # its source is the previous state-changing event (or the snapshot),
        # not the event closing the frame.  Recording gaps do not change
        # state, so skip them when attributing the frame after a gap.
        if event.seq == 0:
            return f"snapshot@{self.t0}"
        idx = event.seq - 1
        while idx >= 0 and self._ordered_events[idx].type == "recording_gap":
            idx -= 1
        if idx < 0:
            return f"snapshot@{self.t0}"
        return self._event_label(self._ordered_events[idx])

    # -- report assembly ---------------------------------------------------

    def _build_reports(self, log_end: float, open_ended: bool) -> ReplayResult:
        reports: dict[str, DocumentReport] = {}
        for doc_id, doc in self.documents.items():
            pieces = sorted(self._pieces.get(doc_id, []), key=lambda p: p.start)
            # The open-ended tail is a zero-length marker for the state in
            # force when the sealed record ends.  It is retained: visible
            # tails close the last segment with end=None, while invisible /
            # undeterminable tails become open-ended intervals so the report
            # never silently hides the final observed state.
            tail_piece = pieces[-1] if pieces and pieces[-1].open_ended else None

            report = DocumentReport(
                document_id=doc_id,
                url=doc.url,
                created_at=doc.created_at,
                destroyed_at=self._destroy_time(doc_id, log_end),
                lifecycle=doc.lifecycle.value,
                lifecycle_events=list(self.lifecycle_log.get(doc_id, [])),
            )

            visible: list[VisibleSegment] = []
            unknowns: list[UndeterminableInterval] = []
            invisibles: list[InvisibleInterval] = []
            total_pxs = 0.0

            i = 0
            n = len(pieces)
            while i < n:
                piece = pieces[i]
                if piece.kind == "visible":
                    segment_pieces = [piece]
                    j = i + 1
                    while j < n and pieces[j].kind == "visible":
                        segment_pieces.append(pieces[j])
                        j += 1

                    tail_piece = segment_pieces[-1]
                    tail_open = tail_piece.open_ended

                    area_intervals: list[AreaInterval] = []
                    segment_pxs = 0.0
                    for sp in segment_pieces:
                        assert sp.area is not None
                        segment_pxs += sp.area * (sp.end - sp.start)
                        interval_end = None if sp.open_ended else sp.end
                        if (
                            area_intervals
                            and area_intervals[-1].end == sp.start
                            and area_intervals[-1].area_px == sp.area
                        ):
                            prev = area_intervals[-1]
                            area_intervals[-1] = AreaInterval(
                                prev.start,
                                interval_end,
                                sp.area,
                                prev.sources + (sp.source,),
                            )
                        else:
                            area_intervals.append(
                                AreaInterval(
                                    sp.start, interval_end, sp.area, (sp.source,)
                                )
                            )

                    if j < n:
                        terminator = pieces[j]
                        end_reason = _END_REASON.get(
                            terminator.reason, terminator.reason
                        )
                        end_event = terminator.source
                        end_value: Optional[float] = terminator.start
                    elif tail_open:
                        end_reason = None
                        end_event = None
                        end_value = None
                    else:
                        end_reason = None
                        end_event = None
                        end_value = tail_piece.end

                    visible.append(
                        VisibleSegment(
                            start=segment_pieces[0].start,
                            end=end_value,
                            start_event=segment_pieces[0].source,
                            end_reason=end_reason,
                            end_event=end_event,
                            area_intervals=tuple(area_intervals),
                            visible_pixel_seconds=segment_pxs,
                        )
                    )
                    total_pxs += segment_pxs
                    i = j
                    continue

                # Merge adjacent pieces of the same non-visible kind.
                kind = piece.kind
                group = [piece]
                j = i + 1
                while j < n and pieces[j].kind == kind:
                    group.append(pieces[j])
                    j += 1
                start = group[0].start
                last_group = group[-1]
                if last_group.open_ended:
                    end: Optional[float] = None
                else:
                    end = last_group.end
                sources = tuple(p.source for p in group)
                reason = group[0].reason
                if kind == "unknown":
                    unknowns.append(
                        UndeterminableInterval(start, end, reason, sources)
                    )
                else:
                    invisibles.append(InvisibleInterval(start, end, reason, sources))
                i = j

            report.visible_segments = visible
            report.undeterminable_intervals = unknowns
            report.invisible_intervals = invisibles
            report.total_visible_pixel_seconds = total_pxs
            reports[doc_id] = report

        return ReplayResult(
            documents=reports,
            events=self._ordered_events,
            gaps=tuple(self.gaps),
            log_start=self.t0,
            log_end=log_end,
            open_ended=open_ended,
        )

    def _destroy_time(
        self, document_id: str, log_end: float
    ) -> Optional[float]:
        doc = self.documents[document_id]
        if doc.lifecycle != Lifecycle.DESTROYED:
            return None
        for transition in reversed(self.lifecycle_log.get(document_id, ())):
            if transition.to_state == Lifecycle.DESTROYED.value:
                return transition.time
        return log_end  # pragma: no cover


def replay(recording: Recording) -> ReplayResult:
    """Convenience wrapper: build an engine and run it once."""
    return ReplayEngine(recording).run()
