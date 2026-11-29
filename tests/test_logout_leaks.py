"""Logout leaks: thumbnails still visible to the next session."""

from __future__ import annotations

import unittest

from _helpers import (
    CacheEntry,
    Grant,
    Redact,
    Scenario,
    Session,
    Thumbnail,
    Window,
    public_thumb,
    redacted_thumb,
)
from thumbaudit import replay


class LogoutLeakTests(unittest.TestCase):
    def _two_session_scenario(self, *, redact_at=None, evict_at=None):
        events = []
        if redact_at is not None:
            events.append(Redact(redact_at, "t_a", "t_a_blur"))
        return Scenario(
            name="logout-leak",
            thumbnails=[
                public_thumb("t_a", "/home/alice/taxes.png"),
                redacted_thumb("t_a_blur", "/home/alice/taxes.png", "t_a"),
            ],
            sessions=[Session("s_alice", "alice", 0, 5), Session("s_bob", "bob", 5, 20)],
            windows=[Window("w_alice", "s_alice", 1, 6, "t_a")],
            caches=[
                CacheEntry("switcher", "e1", 2, window_id="w_alice", evicted_at=evict_at),
                CacheEntry("recent", "e2", 2, window_id="w_alice", evicted_at=evict_at),
            ],
            grants=[],
            events=events,
        )

    def test_caches_survive_logout_and_leak(self):
        result = replay(self._two_session_scenario())
        # Alice works at ticks 2-4; Bob logs in at tick 5 but both caches still
        # resolve to Alice's thumbnail.  The window closing at tick 6 does not
        # evict the entries.
        self.assertEqual(result.visible_at(4), ("t_a",))
        self.assertEqual(result.visible_at(5), ("t_a",))
        self.assertEqual(result.visible_at(19), ("t_a",))
        self.assertEqual(len(result.leaks), 2)
        for leak in result.leaks:
            self.assertEqual(leak.origin_thumbnail_id, "t_a")
            self.assertEqual(leak.thumbnail_id, "t_a")
            self.assertEqual(leak.provenance_session_id, "s_alice")
            self.assertEqual(leak.viewer_session_id, "s_bob")
            self.assertEqual(leak.first_tick, 5)
            self.assertEqual(leak.ticks, tuple(range(5, 20)))
        self.assertEqual(
            {leak.cache_id for leak in result.leaks}, {"switcher", "recent"}
        )

    def test_redaction_clears_leak(self):
        result = replay(self._two_session_scenario(redact_at=5))
        self.assertEqual(result.leaks, ())
        for tick in (5, 6, 10):
            self.assertEqual(result.visible_at(tick), ("t_a_blur",))

    def test_eviction_clears_leak(self):
        result = replay(self._two_session_scenario(evict_at=5))
        self.assertEqual(result.leaks, ())
        self.assertEqual(result.visible_at(4), ("t_a",))
        self.assertEqual(result.visible_at(5), ())


if __name__ == "__main__":
    unittest.main()
