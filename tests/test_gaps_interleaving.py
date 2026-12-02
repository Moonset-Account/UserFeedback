"""Tests for explicit recording gaps and interleaved timelines."""

import unittest

from tests._helpers import base_snapshot, ev, rect, run


def active_doc(doc_id="d1", tab_id="t1"):
    return [
        {
            "document_id": doc_id,
            "url": f"https://example.test/{doc_id}",
            "tab_id": tab_id,
            "lifecycle": "active",
        }
    ]


class TestRecordingGap(unittest.TestCase):
    def test_gap_inside_visible_timeline_becomes_undeterminable(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 30, end=45, reason="sealed-source-overflow"),
            ev("window_moved", 45, window_id="w1",
               rect=rect(0, 0, 50, 50)),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]

        unknown = report.undeterminable_intervals
        self.assertEqual(len(unknown), 1)
        self.assertEqual((unknown[0].start, unknown[0].end), (30.0, 45.0))
        self.assertEqual(unknown[0].reason, "recording_gap")
        self.assertIn("sealed-source-overflow", unknown[0].sources[0])

        # Provable area on both sides; segment is split by the hole.
        self.assertEqual(len(report.visible_segments), 2)
        self.assertEqual(
            report.visible_segments[0].end_reason,
            "undeterminable_recording_gap",
        )
        self.assertEqual(
            report.visible_segments[1].area_intervals[0].area_px, 2500
        )
        self.assertEqual(result.log_end, 45.0)

    def test_trailing_gap_extends_timeline(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [ev("recording_gap", 40, end=60, reason="power-loss")]
        result = run(snapshot, events)
        report = result.documents["d1"]

        unknown = report.undeterminable_intervals
        self.assertEqual(len(unknown), 1)
        self.assertEqual((unknown[0].start, unknown[0].end), (40.0, 60.0))
        self.assertEqual(result.log_end, 60.0)
        self.assertEqual(report.visible_segments[0].end, 40.0)

    def test_gap_does_not_affect_document_created_afterwards(self):
        snapshot = base_snapshot(documents=[])
        events = [
            ev("recording_gap", 10, end=20, reason="x"),
            ev("document_prerendered", 25, document_id="d1",
               url="https://example.test/a", tab_id="t1"),
            ev("document_activated", 30, document_id="d1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(report.undeterminable_intervals, [])
        self.assertEqual(len(report.visible_segments), 1)
        self.assertEqual(report.visible_segments[0].start, 30.0)

    def test_gap_while_bfcache_is_still_undeterminable(self):
        # A gap is a hole in evidence regardless of the last known state:
        # an unrecorded restore could have happened inside it.
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("document_entered_bfcache", 10, document_id="d1"),
            ev("recording_gap", 20, end=30),
            ev("document_restored_from_bfcache", 30, document_id="d1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        unknown = report.undeterminable_intervals
        self.assertEqual(len(unknown), 1)
        self.assertEqual((unknown[0].start, unknown[0].end), (20.0, 30.0))

    def test_event_inside_gap_is_rejected(self):
        from screen_replay import ReplayError

        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 10, end=20),
            ev("window_moved", 15, window_id="w1",
               rect=rect(0, 0, 10, 10)),
        ]
        with self.assertRaises(ReplayError):
            run(snapshot, events)

    def test_overlapping_gaps_are_rejected(self):
        from screen_replay import ReplayError

        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("recording_gap", 10, end=20),
            ev("recording_gap", 15, end=25),
        ]
        with self.assertRaises(ReplayError):
            run(snapshot, events)


class TestInterleaving(unittest.TestCase):
    def test_multiple_documents_windows_tabs_interleaved(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(0, 0, 200, 200),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            tabs=[
                {"tab_id": "t1", "window_id": "w1", "selected": True},
                {"tab_id": "t2", "window_id": "w2", "selected": True},
            ],
            documents=[
                {"document_id": "d1", "url": "https://a.test/",
                 "tab_id": "t1", "lifecycle": "active"},
                {"document_id": "d2", "url": "https://b.test/",
                 "tab_id": "t2", "lifecycle": "prerender"},
            ],
        )
        events = [
            # d2 activates at 10 on the larger window.
            ev("document_activated", 10, document_id="d2"),
            # w2 raised over w1 and moved to cover half of w1 at 20.
            ev("window_moved", 20, window_id="w2",
               rect=rect(50, 0, 100, 100)),
            # Gap at 30-35 affects both alive documents.
            ev("recording_gap", 30, end=35),
            # d1 enters bfcache at 40.
            ev("document_entered_bfcache", 40, document_id="d1"),
        ]
        result = run(snapshot, events)

        d1, d2 = result.documents["d1"], result.documents["d2"]

        # Both documents carry one undeterminable interval over the gap.
        for report in (d1, d2):
            holes = report.undeterminable_intervals
            self.assertEqual(len(holes), 1)
            self.assertEqual((holes[0].start, holes[0].end), (30.0, 35.0))

        # d1: fully covered (provable zero) until w2 moves at 20, then 5000
        # visible pixels until the gap at 30-35, visible again 35-40, then
# bfcache.
        self.assertEqual(len(d1.visible_segments), 2)
        self.assertEqual(
            [a.area_px for a in d1.visible_segments[0].area_intervals],
            [5000],
        )
        self.assertEqual(
            (d1.visible_segments[0].start, d1.visible_segments[0].end),
            (20.0, 30.0),
        )
        self.assertEqual(
            (d1.visible_segments[1].start, d1.visible_segments[1].end),
            (35.0, 40.0),
        )
        self.assertTrue(
            any(i.reason == "bfcache" for i in d1.invisible_intervals)
        )
        self.assertTrue(
            any(
                i.reason == "zero_visible_area"
                for i in d1.invisible_intervals
            )
        )

        # d2: invisible (prerender) until 10, then fully visible 40000,
        # occluded-by-nothing (its own window is top-most) after the move.
        pre = next(i for i in d2.invisible_intervals if i.reason == "prerender")
        self.assertEqual((pre.start, pre.end), (0.0, 10.0))
        self.assertEqual(
            [a.area_px for a in d2.visible_segments[0].area_intervals],
            [40000, 10000],
        )

    def test_pixel_second_accounting_matches_hand_calc(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("window_moved", 10, window_id="w1",
               rect=rect(0, 0, 50, 50)),
            ev("recording_gap", 20, end=25),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        # [0,10): 10000 px * 10s; [10,20): 2500 px * 10s; gap excluded.
        expected = 10000 * 10 + 2500 * 10
        self.assertAlmostEqual(
            report.total_visible_pixel_seconds, float(expected)
        )
        first = report.visible_segments[0]
        self.assertAlmostEqual(
            first.visible_pixel_seconds, 10000 * 10 + 2500 * 10
        )

    def test_same_timestamp_events_use_input_order(self):
        snapshot = base_snapshot(documents=active_doc())
        # Move away then back at the same instant: input order must win,
        # and no zero-length frame may appear.
        events = [
            ev("window_moved", 10, window_id="w1",
               rect=rect(9000, 9000, 10, 10)),
            ev("window_moved", 10, window_id="w1",
               rect=rect(0, 0, 100, 100)),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(len(report.visible_segments), 1)
        self.assertEqual(
            [a.area_px for a in report.visible_segments[0].area_intervals],
            [10000],
        )


if __name__ == "__main__":
    unittest.main()
