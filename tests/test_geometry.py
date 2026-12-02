"""Unit tests for rectangle math and the occlusion/area algorithm."""

import unittest

from screen_replay.geometry import Rect, ReplayError, visible_area


class TestRect(unittest.TestCase):
    def test_basic_properties(self):
        r = Rect(10, 20, 30, 40)
        self.assertEqual((r.right, r.bottom), (40, 60))
        self.assertEqual(r.area, 1200)
        self.assertFalse(r.is_empty)
        self.assertTrue(Rect(0, 0, 0, 10).is_empty)

    def test_half_open_containment(self):
        r = Rect(0, 0, 10, 10)
        self.assertTrue(r.contains(0, 0))
        self.assertFalse(r.contains(10, 10))
        self.assertFalse(r.contains(9.999, 10.0))

    def test_intersection(self):
        a = Rect(0, 0, 100, 100)
        b = Rect(50, 50, 100, 100)
        self.assertEqual(a.intersection(b), Rect(50, 50, 50, 50))
        self.assertIsNone(a.intersection(Rect(100, 0, 10, 10)))
        self.assertTrue(a.intersects(b))
        self.assertFalse(a.intersects(Rect(100, 100, 5, 5)))

    def test_invalid_rect(self):
        with self.assertRaises(ValueError):
            Rect(0, 0, -1, 10)
        with self.assertRaises(TypeError):
            Rect(0.5, 0, 10, 10)

    def test_roundtrip_dict(self):
        r = Rect(1, 2, 3, 4)
        self.assertEqual(Rect.from_dict(r.to_dict()), r)
        with self.assertRaises(ReplayError):
            Rect.from_dict({"x": 0, "y": 0})


class TestVisibleArea(unittest.TestCase):
    MONITOR = Rect(0, 0, 1000, 800)

    def test_fully_visible(self):
        area = visible_area(Rect(100, 100, 200, 100), [self.MONITOR], [])
        self.assertEqual(area, 20000)

    def test_clipped_by_monitor_edge(self):
        area = visible_area(Rect(950, 700, 100, 100), [self.MONITOR], [])
        self.assertEqual(area, 50 * 100)

    def test_entirely_off_screen_is_zero(self):
        area = visible_area(Rect(2000, 2000, 100, 100), [self.MONITOR], [])
        self.assertEqual(area, 0)

    def test_window_spanning_two_monitors(self):
        left = Rect(0, 0, 1000, 800)
        right = Rect(1000, 0, 1000, 800)
        # 1500x400 window straddles the seam: 1000px on the left, 500 right.
        area = visible_area(Rect(500, 100, 1500, 400), [left, right], [])
        self.assertEqual(area, 1500 * 400)

    def test_window_partly_in_monitor_gap(self):
        left = Rect(0, 0, 800, 600)
        right = Rect(1000, 0, 800, 600)
        # Window spans the 200px physical gap between the two monitors.
        area = visible_area(Rect(700, 0, 400, 100), [left, right], [])
        self.assertEqual(area, (100 + 100) * 100)

    def test_occluder_covers_half(self):
        content = Rect(0, 0, 100, 100)
        occluder = Rect(50, 0, 50, 100)
        area = visible_area(content, [self.MONITOR], [occluder])
        self.assertEqual(area, 5000)

    def test_occluder_partial_overlap(self):
        content = Rect(0, 0, 100, 100)
        occluder = Rect(50, 50, 100, 100)
        area = visible_area(content, [self.MONITOR], [occluder])
        self.assertEqual(area, 10000 - 2500)

    def test_full_occlusion(self):
        content = Rect(0, 0, 100, 100)
        occluder = Rect(-10, -10, 200, 200)
        area = visible_area(content, [self.MONITOR], [occluder])
        self.assertEqual(area, 0)

    def test_occluder_off_screen_does_not_count(self):
        content = Rect(0, 0, 100, 100)
        occluder = Rect(2000, 2000, 100, 100)
        area = visible_area(content, [self.MONITOR], [occluder])
        self.assertEqual(area, 10000)

    def test_two_occluders_union_not_double_counted(self):
        content = Rect(0, 0, 100, 100)
        occluders = [Rect(0, 0, 60, 100), Rect(40, 0, 60, 100)]
        area = visible_area(content, [self.MONITOR], occluders)
        self.assertEqual(area, 0)

    def test_no_monitors_means_zero(self):
        self.assertEqual(visible_area(Rect(0, 0, 10, 10), [], []), 0)

    def test_disjoint_monitor_set(self):
        monitors = [Rect(0, 0, 100, 100), Rect(500, 500, 100, 100)]
        self.assertEqual(
            visible_area(Rect(0, 0, 100, 100), monitors, []), 10000
        )
        self.assertEqual(
            visible_area(Rect(550, 550, 100, 100), monitors, []), 2500
        )


if __name__ == "__main__":
    unittest.main()
