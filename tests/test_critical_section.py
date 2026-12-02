"""Structural proof that the claim decision runs inside the critical section.

Thread-based tests verify the functional contract (exactly one new claim) but
cannot by themselves prove a missing lock would be caught: under CPython the
GIL makes the unsynchronised window very hard to hit.  This module instead
asserts the invariant directly: every read of the image set and every write
into the image/request maps must occur while the ledger's lock is held.
"""

import threading
import unittest

from ringcred.core import keygen, sign
from ringcred.group import build_small_group
from ringcred.ledger import RedemptionLedger


class _TrackingLock:
    """Non-reentrant lock that records whether it is currently held."""

    def __init__(self):
        self._inner = threading.Lock()
        self.held = False

    def __enter__(self):
        self._inner.acquire()
        self.held = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.held = False
        self._inner.release()
        return False


class _WatchedDict(dict):
    """Dict that refuses any access made outside the ledger's critical section."""

    def __init__(self, tracker, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tracker = tracker

    def _assert_held(self, what):
        if not self.tracker.held:
            raise AssertionError("%s occurred outside the critical section" % what)

    def __contains__(self, key):
        self._assert_held("membership read")
        return super().__contains__(key)

    def get(self, key, default=None):
        self._assert_held("get")
        return super().get(key, default)

    def __setitem__(self, key, value):
        self._assert_held("write")
        super().__setitem__(key, value)


class TestCriticalSectionStructure(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys = [keygen(self.g, b"k%d" % i) for i in range(3)]
        self.ring = [pub for _, pub in self.keys]

    def _instrument(self, ledger):
        tracker = _TrackingLock()
        ledger._lock = tracker
        ledger._images = _WatchedDict(tracker, ledger._images)
        ledger._requests = _WatchedDict(tracker, ledger._requests)
        return tracker

    def test_issue_path_checks_and_writes_only_under_lock(self):
        ledger = RedemptionLedger(self.g, "scope", 7, self.ring)
        self._instrument(ledger)
        x, _ = self.keys[1]
        sig = sign(self.g, self.ring, "scope", 7, b"m", 1, x, b"n")
        outcome = ledger.redeem(b"m", sig)
        # If the image check or the insert had happened outside the lock,
        # _WatchedDict would have raised instead of issuing.
        self.assertEqual(outcome.status, "issued")
        self.assertTrue(ledger.is_image_used(sig.image))

    def test_replay_path_reads_only_under_lock(self):
        ledger = RedemptionLedger(self.g, "scope", 8, self.ring)
        self._instrument(ledger)
        x, _ = self.keys[0]
        sig = sign(self.g, self.ring, "scope", 8, b"m", 0, x, b"n")
        self.assertEqual(ledger.redeem(b"m", sig).status, "issued")
        self.assertEqual(ledger.redeem(b"m", sig).status, "replayed")

    def test_duplicate_image_decision_reads_only_under_lock(self):
        ledger = RedemptionLedger(self.g, "scope", 9, self.ring)
        self._instrument(ledger)
        x, _ = self.keys[2]
        sig_a = sign(self.g, self.ring, "scope", 9, b"a", 2, x, b"na")
        sig_b = sign(self.g, self.ring, "scope", 9, b"b", 2, x, b"nb")
        self.assertEqual(ledger.redeem(b"a", sig_a).status, "issued")
        self.assertEqual(ledger.redeem(b"b", sig_b).status, "rejected")

    def test_watched_dict_detects_unlocked_access(self):
        # Self-check of the instrumentation: an access outside the lock is
        # flagged, so the tests above are meaningful.
        tracker = _TrackingLock()
        d = _WatchedDict(tracker)
        with self.assertRaises(AssertionError):
            d["k"] = 1
        with self.assertRaises(AssertionError):
            1 in d
        with tracker:
            d["k"] = 1
            self.assertIn("k", d)


if __name__ == "__main__":
    unittest.main()
