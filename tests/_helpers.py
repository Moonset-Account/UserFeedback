"""Shared fixtures for synthetic sealed records."""

from screen_replay.loader import load_records


def base_snapshot(
    monitors=None,
    windows=None,
    tabs=None,
    documents=None,
    current_desktop=0,
    time=0.0,
):
    """A single 1000x800 monitor with one 100x100 opaque window by default."""
    if monitors is None:
        monitors = [{"monitor_id": "m1", "rect": rect(0, 0, 1000, 800)}]
    if windows is None:
        windows = [
            {
                "window_id": "w1",
                "rect": rect(0, 0, 100, 100),
                "opaque": True,
                "desktop": 0,
                "z_order": 0,
            }
        ]
    if tabs is None:
        tabs = [{"tab_id": "t1", "window_id": "w1", "selected": True}]
    return {
        "time": time,
        "current_desktop": current_desktop,
        "monitors": monitors,
        "windows": windows,
        "tabs": tabs,
        "documents": documents or [],
    }


def rect(x, y, width, height):
    return {"x": x, "y": y, "width": width, "height": height}


def run(snapshot, events):
    recording = load_records({"snapshot": snapshot, "events": events})
    from screen_replay.engine import ReplayEngine

    return ReplayEngine(recording).run()


def ev(event_type, time, **kwargs):
    return {"type": event_type, "time": time, **kwargs}
