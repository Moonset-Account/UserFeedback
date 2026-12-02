"""Tests for document lifecycle: prerender, activation, bfcache, destroy.

Also covers same-URL distinct document instances and tab movement between
windows.
"""

import unittest

from tests._helpers import base_snapshot, ev, rect, run


def doc_snapshot(documents):
    return base_snapshot(documents=documents)


class TestLifecycle(unittest.TestCase):
    def test_prerender_is_invisible_then_activated(self):
        snapshot = doc_snapshot(
            [
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "prerender",
                }
            ]
        )
        events = [
            ev("document_activated", 10, document_id="d1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]

        self.assertEqual(len(report.visible_segments), 1)
        segment = report.visible_segments[0]
        self.assertEqual(segment.start, 10)
        self.assertIsNone(segment.end)
        self.assertEqual(len(segment.area_intervals), 1)
        self.assertEqual(segment.area_intervals[0].area_px, 10000)
        self.assertIn("document_activated", segment.start_event)

        # The prerender portion is provably invisible.
        self.assertTrue(
            any(i.reason == "prerender" for i in report.invisible_intervals)
        )
        pre = next(i for i in report.invisible_intervals if i.reason == "prerender")
        self.assertEqual((pre.start, pre.end), (0.0, 10.0))

        self.assertEqual(
            [e.to_state for e in report.lifecycle_events],
            ["prerender", "active"],
        )

    def test_bfcache_round_trip_splits_segments(self):
        snapshot = doc_snapshot(
            [
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "active",
                }
            ]
        )
        events = [
            ev("document_entered_bfcache", 20, document_id="d1"),
            ev("document_restored_from_bfcache", 40, document_id="d1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]

        self.assertEqual(len(report.visible_segments), 2)
        first, second = report.visible_segments
        self.assertEqual((first.start, first.end), (0.0, 20.0))
        self.assertEqual(first.end_reason, "entered_bfcache")
        self.assertEqual((second.start, second.end), (40.0, None))
        self.assertIn("restored_from_bfcache", second.start_event)

        cached = next(
            i for i in report.invisible_intervals if i.reason == "bfcache"
        )
        self.assertEqual((cached.start, cached.end), (20.0, 40.0))

        self.assertEqual(
            [e.to_state for e in report.lifecycle_events],
            ["active", "bfcache", "active"],
        )

    def test_destroy_ends_segment_and_marks_destroyed_at(self):
        snapshot = doc_snapshot(
            [
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "active",
                }
            ]
        )
        events = [ev("document_destroyed", 30, document_id="d1")]
        result = run(snapshot, events)
        report = result.documents["d1"]

        self.assertEqual(report.destroyed_at, 30)
        self.assertEqual(len(report.visible_segments), 1)
        segment = report.visible_segments[0]
        self.assertEqual((segment.start, segment.end), (0.0, 30.0))
        self.assertEqual(segment.end_reason, "document_destroyed")
        self.assertIn("document_destroyed", segment.end_event)

        destroyed = next(
            i for i in report.invisible_intervals if i.reason == "document_destroyed"
        )
        self.assertEqual(destroyed.start, 30.0)

    def test_same_url_two_document_instances_are_timed_independently(self):
        snapshot = doc_snapshot(
            [
                {
                    "document_id": "d1",
                    "url": "https://example.test/same",
                    "tab_id": "t1",
                    "lifecycle": "active",
                },
            ]
        )
        events = [
            ev("document_prerendered", 5, document_id="d2",
               url="https://example.test/same", tab_id="t1"),
            ev("document_destroyed", 15, document_id="d1"),
            ev("document_activated", 25, document_id="d2"),
        ]
        result = run(snapshot, events)

        self.assertEqual(set(result.documents), {"d1", "d2"})
        d1, d2 = result.documents["d1"], result.documents["d2"]
        self.assertEqual(d1.url, d2.url)

        self.assertEqual(len(d1.visible_segments), 1)
        self.assertEqual((d1.visible_segments[0].start, d1.visible_segments[0].end),
                         (0.0, 15.0))

        # d2 prerenders from 5 to 25 (invisible), then becomes visible.
        self.assertEqual(len(d2.visible_segments), 1)
        self.assertEqual(d2.visible_segments[0].start, 25.0)
        self.assertEqual(
            [e.to_state for e in d2.lifecycle_events],
            ["prerender", "active"],
        )

    def test_tab_moves_between_windows_without_losing_document(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(200, 200, 50, 50),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            tabs=[
                {"tab_id": "t1", "window_id": "w1", "selected": True},
            ],
            documents=[
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "active",
                }
            ],
        )
        events = [
            ev("tab_attached", 12, tab_id="t1", window_id="w2"),
            ev("tab_attached", 30, tab_id="t1", window_id="w1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(len(report.visible_segments), 1)
        segment = report.visible_segments[0]
        # One continuous segment but three distinct area intervals.
        self.assertEqual([a.area_px for a in segment.area_intervals],
                         [10000, 2500, 10000])
        self.assertEqual(segment.area_intervals[1].start, 12.0)
        self.assertEqual(segment.area_intervals[2].start, 30.0)
        self.assertIn("tab_attached", segment.area_intervals[1].sources[0])

    def test_deselected_tab_is_invisible(self):
        snapshot = base_snapshot(
            documents=[
                {
                    "document_id": "d1",
                    "url": "https://example.test/a",
                    "tab_id": "t1",
                    "lifecycle": "active",
                }
            ]
        )
        events = [
            ev("tab_deselected", 10, tab_id="t1"),
            ev("tab_selected", 20, tab_id="t1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(len(report.visible_segments), 2)
        self.assertTrue(
            any(i.reason == "tab_not_selected" for i in report.invisible_intervals)
        )

    def test_invalid_bfcache_transition_rejected(self):
        snapshot = doc_snapshot(
            [
                {
                    "document_id": "d1",
                    "url": "u",
                    "tab_id": "t1",
                    "lifecycle": "prerender",
                }
            ]
        )
        from screen_replay import ReplayError

        with self.assertRaises(ReplayError):
            run(snapshot, [ev("document_entered_bfcache", 5, document_id="d1")])


if __name__ == "__main__":
    unittest.main()
