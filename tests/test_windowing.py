import unittest

from batchmerge import OverlapRule, Request, VersionSpec, plan_windows


def spec(**overrides):
    base = dict(
        version_id="v1",
        window_size=4,
        stride=4,
        overlap_rule=OverlapRule.FIRST,
    )
    base.update(overrides)
    return VersionSpec(**base)


class WindowingTest(unittest.TestCase):
    def test_no_overlap_covers_all_positions(self):
        req = Request("r1", "c1", "v1", token_count=8)
        windows = plan_windows(req, spec())
        self.assertEqual([(w.start, w.end) for w in windows],
                         [(0, 4), (4, 8)])
        self.assertTrue(windows[0].is_boundary)
        self.assertTrue(windows[-1].is_boundary)
        covered = sorted({p for w in windows for p in range(w.start, w.end)})
        self.assertEqual(covered, list(range(8)))

    def test_overlapping_windows_cover_every_position(self):
        req = Request("r2", "c1", "v1", token_count=10)
        windows = plan_windows(req, spec(window_size=4, stride=2))
        self.assertEqual([(w.start, w.end) for w in windows],
                         [(0, 4), (2, 6), (4, 8), (6, 10)])
        covered = sorted({p for w in windows for p in range(w.start, w.end)})
        self.assertEqual(covered, list(range(10)))
        # 只有首尾窗口是边界窗口，中间窗口长度等于 window_size。
        self.assertTrue(windows[0].is_boundary)
        self.assertTrue(windows[-1].is_boundary)
        self.assertFalse(windows[1].is_boundary)
        self.assertFalse(windows[2].is_boundary)

    def test_sequence_shorter_than_window_is_single_boundary(self):
        req = Request("r3", "c1", "v1", token_count=3)
        windows = plan_windows(req, spec())
        self.assertEqual(len(windows), 1)
        self.assertEqual((windows[0].start, windows[0].end), (0, 3))
        self.assertTrue(windows[0].is_boundary)

    def test_empty_request_has_no_windows(self):
        req = Request("r4", "c1", "v1", token_count=0)
        self.assertEqual(plan_windows(req, spec()), [])

    def test_window_ids_stable_and_prefixed_by_request(self):
        req = Request("r5", "c1", "v1", token_count=10)
        windows = plan_windows(req, spec(window_size=4, stride=2))
        self.assertEqual([w.window_id for w in windows],
                         [f"r5:w{i}" for i in range(4)])
        self.assertTrue(all(w.request_id == "r5" for w in windows))

    def test_version_mismatch_rejected(self):
        req = Request("r6", "c1", "v1", token_count=4)
        other = spec(version_id="v2")
        with self.assertRaises(ValueError):
            plan_windows(req, other)

    def test_invalid_specs_rejected(self):
        with self.assertRaises(ValueError):
            VersionSpec("v", window_size=0, stride=1,
                        overlap_rule=OverlapRule.FIRST)
        with self.assertRaises(ValueError):
            VersionSpec("v", window_size=4, stride=5,
                        overlap_rule=OverlapRule.FIRST)
        with self.assertRaises(ValueError):
            VersionSpec("v", window_size=4, stride=2,
                        overlap_rule=OverlapRule.FIRST, max_attempts=0)
        with self.assertRaises(ValueError):
            VersionSpec("v", window_size=4, stride=2,
                        overlap_rule=OverlapRule.FIRST, boundary_timeout=0)
        with self.assertRaises(ValueError):
            VersionSpec("v", window_size=4, stride=2,
                        overlap_rule=OverlapRule.FIRST,
                        valid_after=10.0, valid_before=5.0)

    def test_version_active_window(self):
        s = VersionSpec("v", 4, 2, OverlapRule.FIRST,
                        valid_after=2.0, valid_before=8.0)
        self.assertFalse(s.active_at(1.9))
        self.assertTrue(s.active_at(2.0))
        self.assertTrue(s.active_at(7.9))
        self.assertFalse(s.active_at(8.0))


if __name__ == "__main__":
    unittest.main()
