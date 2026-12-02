"""Tests for window stacking, occlusion, virtual desktops and monitors."""

import unittest

from tests._helpers import base_snapshot, ev, rect, run


def active_doc():
    return [
        {
            "document_id": "d1",
            "url": "https://example.test/a",
            "tab_id": "t1",
            "lifecycle": "active",
        }
    ]


class TestOcclusion(unittest.TestCase):
    def test_second_window_covers_half(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                # Not overlapping yet; moved into place by an event.
                {"window_id": "w2", "rect": rect(500, 500, 50, 100),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_moved", 10, window_id="w2",
               rect=rect(50, 0, 50, 100)),
            ev("window_moved", 20, window_id="w2",
               rect=rect(500, 500, 50, 100)),
        ]
        result = run(snapshot, events)
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual(
            [a.area_px for a in segment.area_intervals], [10000, 5000, 10000]
        )
        self.assertIn("window_moved", segment.area_intervals[1].sources[0])

    def test_lower_window_never_occludes_higher_window(self):
        snapshot = base_snapshot(
            windows=[
                # w2 starts on top but is moved away; raising w1 must invert
                # the stacking order.
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(50, 0, 50, 100),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_raised", 10, window_id="w1"),
        ]
        result = run(snapshot, events)
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual([a.area_px for a in segment.area_intervals], [5000, 10000])
        self.assertIn("window_raised", segment.area_intervals[1].sources[0])

    def test_transparent_window_does_not_occlude(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_opacity_changed", 10, window_id="w2", opaque=False),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        # Fully covered first (provable zero -> invisible), then the now
        # transparent upper window reveals all 10000 pixels.
        self.assertTrue(
            any(
                i.reason == "zero_visible_area"
                for i in report.invisible_intervals
            )
        )
        visible = report.visible_segments[0]
        self.assertEqual(visible.start, 10.0)
        self.assertEqual(visible.area_intervals[0].area_px, 10000)

    def test_window_closing_releases_occlusion(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 1},
            ],
            documents=active_doc(),
        )
        events = [ev("window_closed", 10, window_id="w2")]
        result = run(snapshot, events)
        report = result.documents["d1"]
        # Before t=10 the upper window fully covers w1 (provable zero);
        # after it closes, a single open-ended visible segment appears.
        self.assertEqual(len(report.visible_segments), 1)
        visible = report.visible_segments[0]
        self.assertEqual(visible.start, 10.0)
        self.assertIsNone(visible.end)
        self.assertEqual(visible.area_intervals[0].area_px, 10000)
        self.assertTrue(
            any(
                i.reason == "zero_visible_area"
                for i in report.invisible_intervals
            )
        )

    def test_window_moved_across_two_monitors(self):
        snapshot = base_snapshot(
            monitors=[
                {"monitor_id": "m1", "rect": rect(0, 0, 1000, 800)},
                {"monitor_id": "m2", "rect": rect(1000, 0, 1000, 800)},
            ],
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_moved", 10, window_id="w1",
               rect=rect(900, 0, 200, 100)),
        ]
        result = run(snapshot, events)
        segment = result.documents["d1"].visible_segments[0]
        # 100px on each screen after the move.
        self.assertEqual(
            [a.area_px for a in segment.area_intervals], [10000, 20000]
        )

    def test_window_partly_in_physical_monitor_gap(self):
        snapshot = base_snapshot(
            monitors=[
                {"monitor_id": "m1", "rect": rect(0, 0, 800, 600)},
                {"monitor_id": "m2", "rect": rect(1000, 0, 800, 600)},
            ],
            windows=[
                {"window_id": "w1", "rect": rect(700, 0, 400, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
            ],
            documents=active_doc(),
        )
        result = run(snapshot, [])
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual(segment.area_intervals[0].area_px, 200 * 100)

    def test_window_moved_off_screen_becomes_invisible_then_returns(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("window_moved", 10, window_id="w1",
               rect=rect(5000, 5000, 100, 100)),
            ev("window_moved", 20, window_id="w1",
               rect=rect(0, 0, 100, 100)),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        self.assertEqual(len(report.visible_segments), 2)
        self.assertTrue(
            any(
                i.reason == "zero_visible_area"
                for i in report.invisible_intervals
            )
        )
        off_screen = next(
            i
            for i in report.invisible_intervals
            if i.reason == "zero_visible_area"
        )
        self.assertEqual((off_screen.start, off_screen.end), (10.0, 20.0))

    def test_monitors_changed_recomputes_area(self):
        snapshot = base_snapshot(
            monitors=[
                {"monitor_id": "m1", "rect": rect(0, 0, 1000, 800)},
            ],
            documents=active_doc(),
        )
        events = [
            ev(
                "monitors_changed",
                10,
                monitors=[
                    {"monitor_id": "m1", "rect": rect(0, 0, 50, 100)},
                ],
            ),
        ]
        result = run(snapshot, events)
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual([a.area_px for a in segment.area_intervals], [10000, 5000])


class TestVirtualDesktop(unittest.TestCase):
    def test_window_on_other_desktop_is_invisible(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_desktop_changed", 10, window_id="w1", desktop=1),
            ev("desktop_switched", 20, desktop=1),
            ev("desktop_switched", 30, desktop=0),
            ev("window_desktop_changed", 40, window_id="w1", desktop=0),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        reasons = [(i.start, i.end, i.reason) for i in report.invisible_intervals]
        self.assertIn((10.0, 20.0, "other_virtual_desktop"), reasons)
        # On desktop 1 while showing desktop 0: still invisible.
        self.assertIn((30.0, 40.0, "other_virtual_desktop"), reasons)
        # Visible while the current desktop matches (20-30 and after 40).
        self.assertGreaterEqual(len(report.visible_segments), 2)

    def test_occluder_on_other_desktop_ignored(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 0, "z_order": 0},
                {"window_id": "w2", "rect": rect(0, 0, 100, 100),
                 "opaque": True, "desktop": 2, "z_order": 1},
            ],
            documents=active_doc(),
        )
        result = run(snapshot, [])
        segment = result.documents["d1"].visible_segments[0]
        self.assertEqual(segment.area_intervals[0].area_px, 10000)


class TestMissingGeometry(unittest.TestCase):
    def test_window_without_rect_is_undeterminable(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": None,
                 "opaque": True, "desktop": 0, "z_order": 0},
            ],
            documents=active_doc(),
        )
        result = run(snapshot, [])
        report = result.documents["d1"]
        self.assertEqual(report.visible_segments, [])
        self.assertEqual(len(report.undeterminable_intervals), 1)
        self.assertEqual(
            report.undeterminable_intervals[0].reason, "window_rect_missing"
        )

    def test_detached_tab_is_undeterminable_until_reattached(self):
        snapshot = base_snapshot(documents=active_doc())
        events = [
            ev("tab_detached", 10, tab_id="t1"),
            ev("tab_attached", 20, tab_id="t1", window_id="w1"),
            ev("tab_selected", 20, tab_id="t1"),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        unknown = report.undeterminable_intervals
        self.assertEqual(len(unknown), 1)
        self.assertEqual((unknown[0].start, unknown[0].end), (10.0, 20.0))
        self.assertEqual(unknown[0].reason, "tab_not_attached")
        self.assertEqual(len(report.visible_segments), 2)

    def test_missing_geometry_then_restored_seals_unknown_interval(self):
        snapshot = base_snapshot(
            windows=[
                {"window_id": "w1", "rect": None,
                 "opaque": True, "desktop": 0, "z_order": 0},
            ],
            documents=active_doc(),
        )
        events = [
            ev("window_moved", 15, window_id="w1",
               rect=rect(0, 0, 40, 60)),
        ]
        result = run(snapshot, events)
        report = result.documents["d1"]
        unknown = report.undeterminable_intervals
        self.assertEqual(len(unknown), 1)
        self.assertEqual(
            (unknown[0].start, unknown[0].end, unknown[0].reason),
            (0.0, 15.0, "window_rect_missing"),
        )
        # Once geometry is sealed again, a provable visible segment starts.
        self.assertEqual(len(report.visible_segments), 1)
        segment = report.visible_segments[0]
        self.assertEqual(segment.start, 15.0)
        self.assertEqual(segment.area_intervals[0].area_px, 2400)


if __name__ == "__main__":
    unittest.main()
