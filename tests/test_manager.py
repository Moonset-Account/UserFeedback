import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from weight_versions import (
    MicrobatchStateError,
    UnknownMicrobatchError,
    WeightVersionManager,
)


class TestForwardBackwardIdentity(unittest.TestCase):
    def test_backward_reads_version_seen_at_forward(self):
        mgr = WeightVersionManager()
        seen = mgr.forward("a")
        mgr.update_weights()
        mgr.update_weights()
        # Weights moved on twice, but backward must get the forward-time version.
        self.assertEqual(mgr.backward("a"), seen)
        self.assertEqual(seen, 0)
        self.assertEqual(mgr.current_version, 2)

    def test_recompute_returns_pinned_version_without_releasing(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        mgr.update_weights()
        self.assertEqual(mgr.recompute("a"), 0)
        self.assertEqual(mgr.recompute("a"), 0)  # recompute keeps the pin
        self.assertEqual(mgr.refcount(0), 1)
        self.assertEqual(mgr.backward("a"), 0)
        self.assertEqual(mgr.refcount(0), 0)

    def test_interleaved_microbatches_each_get_their_own_version(self):
        mgr = WeightVersionManager()
        mgr.forward("m1")          # v0
        mgr.update_weights()       # v1
        mgr.forward("m2")          # v1
        mgr.update_weights()       # v2
        mgr.forward("m3")          # v2
        self.assertEqual(mgr.backward("m2"), 1)
        self.assertEqual(mgr.recompute("m1"), 0)
        self.assertEqual(mgr.backward("m3"), 2)
        self.assertEqual(mgr.backward("m1"), 0)


class TestSharedVersionsAndCancel(unittest.TestCase):
    def test_cancel_releases_only_its_own_reference(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        mgr.forward("b")           # both share v0
        self.assertEqual(mgr.refcount(0), 2)
        mgr.cancel("a")            # releases only a's reference
        self.assertEqual(mgr.refcount(0), 1)
        self.assertTrue(mgr.is_live(0))
        self.assertEqual(mgr.backward("b"), 0)
        self.assertEqual(mgr.refcount(0), 0)

    def test_version_dies_only_when_unpinned_and_not_current(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        mgr.cancel("a")
        self.assertTrue(mgr.is_live(0))   # still the current version
        mgr.update_weights()
        self.assertFalse(mgr.is_live(0))  # unpinned and stale: collectable
        self.assertEqual(mgr.live_versions(), frozenset({1}))

    def test_cancel_returns_the_pinned_version(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        mgr.update_weights()
        self.assertEqual(mgr.cancel("a"), 0)


class TestMisuseDetection(unittest.TestCase):
    def test_unknown_microbatch(self):
        mgr = WeightVersionManager()
        with self.assertRaises(UnknownMicrobatchError):
            mgr.backward("nope")
        with self.assertRaises(UnknownMicrobatchError):
            mgr.recompute("nope")
        with self.assertRaises(UnknownMicrobatchError):
            mgr.cancel("nope")

    def test_double_release_rejected(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        mgr.backward("a")
        with self.assertRaises(MicrobatchStateError):
            mgr.backward("a")
        with self.assertRaises(MicrobatchStateError):
            mgr.cancel("a")
        with self.assertRaises(MicrobatchStateError):
            mgr.recompute("a")

    def test_duplicate_forward_rejected(self):
        mgr = WeightVersionManager()
        mgr.forward("a")
        with self.assertRaises(MicrobatchStateError):
            mgr.forward("a")
        mgr.backward("a")
        with self.assertRaises(MicrobatchStateError):
            mgr.forward("a")  # id may not be reused after release either


if __name__ == "__main__":
    unittest.main()
