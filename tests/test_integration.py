"""Integration and extra boundary tests over the full replay pipeline.

These scenarios exercise several mechanisms at once (lifecycle + stacking +
monitors + gaps) and the structure of the serialised report.
"""

import json
import unittest

from screen_replay import ReplayError, load_records
from screen_replay.engine import replay

from tests._helpers import base_snapshot, ev, rect, run


def active_doc(doc_id="d1", tab_id="t1", url="https://example.test/a"):
    return [
        {"document_id": doc_id, "url": url, "tab_id": tab_id,
         "lifecycle": "active"}
    ]


class TestWindowLifecycleEvents(unittest.TestCase):
    def test_window_opened_then_focused_and_occludes(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("window_opened", 10, window_id="w2",
               rect=rect(0, 0, 100, 50)),
            # w2 starts above w1 (new windows get the highest z-order) and
            # already covers the top half of w1.
            ev("window_focused", 20, window_id="w1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(
            [a.area_px for a in report.visible_segments[0].area_intervals],
            [10000, 5000, 10000],
        )
        self.assertEqual(
            report.visible_segments[0].area_intervals[1].start, 10.0
        )

    def test_selecting_tab_deselects_other_tab_in_same_window(self):
        snapshot = base_snapshot(
            tabs=[
                {"tab_id": "t1", "window_id": "w1", "selected": True},
                {"tab_id": "t2", "window_id": "w1", "selected": False},
            ],
            documents=active_doc()
            + [
                {"document_id": "d2", "url": "https://b.test/",
                 "tab_id": "t2", "lifecycle": "active"}
            ],
        )
        events = [ev("tab_selected", 10, tab_id="t2")]
        result = run(snapshot, events)
        d1, d2 = result.documents["d1"], result.documents["d2"]
        # The selection switch is mutual exclusion inside one window.
        self.assertEqual(len(d1.visible_segments), 1)
        self.assertEqual(d1.visible_segments[0].end, 10.0)
        self.assertEqual(d2.visible_segments[0].start, 10.0)

    def test_prerender_started_mid_recording_never_shows_before_activation(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("document_prerendered", 8, document_id="d2",
               url="https://pre.test/", tab_id="t1"),
            ev("window_moved", 12, window_id="w1", rect=rect(0, 0, 40, 40)),
            ev("document_activated", 20, document_id="d2"),
        ]
        result = run(snapshot, events)
        d2 = result.documents["d2"]
        # No visible segment before activation.
        self.assertEqual(d2.visible_segments[0].start, 20.0)
        pre = next(i for i in d2.invisible_intervals if i.reason == "prerender")
        self.assertEqual((pre.start, pre.end), (8.0, 20.0))
        # After activation it inherits the current (smaller) window geometry.
        self.assertEqual(
            d2.visible_segments[0].area_intervals[0].area_px, 1600
        )


class TestReportStructure(unittest.TestCase):
    def test_full_report_dict_shape(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 15, end=18, reason="sealed"),
            ev("document_destroyed", 25, document_id="d1"),
        ]
        result = replay(load_records({"snapshot": snapshot, "events": events}))
        payload = result.to_dict()
        self.assertEqual(payload["log_start"], 0.0)
        # No trailing gap: the state after the final event stays open-ended.
        self.assertTrue(payload["open_ended"])
        self.assertEqual(payload["gaps"], [
            {"start": 15.0, "end": 18.0, "reason": "sealed"}
        ])
        doc = payload["documents"]["d1"]
        self.assertEqual(doc["destroyed_at"], 25.0)
        self.assertEqual(doc["lifecycle"], "destroyed")
        self.assertTrue(doc["visible_segments"])
        self.assertTrue(doc["undeterminable_intervals"])
        # Every serialised value must be JSON-native.
        json.dumps(payload)

    def test_equal_adjacent_areas_merge_into_one_interval(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            # Two moves that leave the on-screen area unchanged.
            ev("window_moved", 10, window_id="w1",
               rect=rect(0, 0, 100, 100)),
            ev("window_raised", 20, window_id="w1"),
        ]
        result = run(snapshot, events)
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual(len(segment.area_intervals), 1)
        self.assertEqual(segment.area_intervals[0].area_px, 10000)
        self.assertIsNone(segment.area_intervals[0].end)
        self.assertGreaterEqual(len(segment.area_intervals[0].sources), 1)

    def test_multiple_gaps_each_become_undeterminable(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 10, end=12),
            ev("recording_gap", 20, end=24),
        ]
        result = run(snapshot, events)
        holes = result.documents["d1"].undeterminable_intervals
        self.assertEqual(
            [(h.start, h.end) for h in holes], [(10.0, 12.0), (20.0, 24.0)]
        )
        # The second gap is a trailing gap that seals the timeline, so the
        # provable portions are [0,10) and [12,20): two visible segments.
        self.assertEqual(len(result.documents["d1"].visible_segments), 2)
        self.assertFalse(result.open_ended)
        self.assertEqual(result.log_end, 24.0)

    def test_non_trailing_gap_keeps_timeline_open(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 10, end=12),
            ev("window_raised", 15, window_id="w1"),
        ]
        result = run(snapshot, events)
        self.assertTrue(result.open_ended)
        # One hole and two visible segments, the last one open-ended.
        holes = result.documents["d1"].undeterminable_intervals
        self.assertEqual([(h.start, h.end) for h in holes], [(10.0, 12.0)])
        segments = result.documents["d1"].visible_segments
        self.assertEqual(len(segments), 2)
        self.assertIsNone(segments[-1].end)


class TestInputValidation(unittest.TestCase):
    def test_window_move_requires_rect(self):
        snapshot = base_snapshot(documents=active_doc())
        raw = {
            "snapshot": snapshot,
            "events": [{"type": "window_moved", "time": 5,
                        "window_id": "w1"}],
        }
        # Loader accepts the event shape; the engine must reject the missing
        # geometry explicitly rather than guessing.
        with self.assertRaises(ReplayError):
            replay(load_records(raw))

    def test_event_time_before_snapshot_rejected(self):
        snapshot = base_snapshot(documents=active_doc())
        raw = {"snapshot": snapshot,
               "events": [ev("window_raised", -1, window_id="w1")]}
        with self.assertRaises(ReplayError):
            replay(load_records(raw))

    def test_duplicate_window_open_rejected(self):
        snapshot = base_snapshot(documents=active_doc())
        raw = {
            "snapshot": snapshot,
            "events": [ev("window_opened", 5, window_id="w1")],
        }
        with self.assertRaises(ReplayError):
            replay(load_records(raw))


if __name__ == "__main__":
    unittest.main()
