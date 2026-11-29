"""Replay correctness: normal lifetimes, reference sharing and eviction."""

from __future__ import annotations

import unittest

from _helpers import (
    CacheEntry,
    Grant,
    Scenario,
    Session,
    Thumbnail,
    Window,
    public_thumb,
)
from thumbaudit import replay


class NormalLifetimeTests(unittest.TestCase):
    def test_single_session_never_leaks(self):
        scenario = Scenario(
            name="single-session",
            thumbnails=[public_thumb("t1", "/home/alice/notes.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[
                CacheEntry("switcher", "e1", 2, window_id="w1"),
                CacheEntry("recent", "e2", 2, window_id="w1"),
            ],
            grants=[],
            events=[],
        )
        result = replay(scenario)
        self.assertEqual(result.leaks, ())
        # Both surfaces are visible only while the session owns the machine.
        self.assertEqual(result.visible_at(2), ("t1",))
        self.assertEqual(result.visible_at(10), ())
        for obs in result.observations:
            self.assertFalse(obs.leak)

    def test_shared_thumbnail_across_two_window_instances(self):
        # Two windows of the same session reference the same thumbnail.  The
        # caches point at different windows, so closing one window must not
        # make the other entry disappear.
        scenario = Scenario(
            name="shared-refs",
            thumbnails=[public_thumb("t1", "/home/alice/notes.png")],
            sessions=[Session("s1", "alice", 0, 20)],
            windows=[
                Window("w1", "s1", 1, 8, "t1"),
                Window("w2", "s1", 3, 15, "t1"),
            ],
            caches=[
                CacheEntry("switcher", "e1", 2, window_id="w1"),
                CacheEntry("switcher", "e2", 4, window_id="w2"),
            ],
            grants=[],
            events=[],
        )
        result = replay(scenario)
        # e1 keeps resolving to t1 even after w1 closes at tick 8.
        self.assertEqual(
            {o.thumbnail_id for o in result.entry_timeline("switcher", "e1") if o.visible},
            {"t1"},
        )
        for tick in (9, 10, 14):
            self.assertEqual(result.visible_at(tick), ("t1",))
        # Both entries survive window closure; nothing leaks inside one session.
        self.assertEqual(result.leaks, ())

    def test_explicit_entry_binding_survives_all_windows(self):
        scenario = Scenario(
            name="explicit-binding",
            thumbnails=[public_thumb("t1", "/home/alice/notes.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 3, "t1")],
            caches=[CacheEntry("recent", "pin", 0, thumbnail_id="t1", origin_session_id="s1")],
            grants=[],
            events=[],
        )
        result = replay(scenario)
        # Pinned before the window existed, still alive long after it closed.
        for tick in (0, 2, 9):
            self.assertEqual(result.visible_at(tick), ("t1",))
        self.assertEqual(result.leaks, ())

    def test_eviction_ends_visibility(self):
        scenario = Scenario(
            name="eviction",
            thumbnails=[public_thumb("t1", "/home/alice/notes.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1", evicted_at=6)],
            grants=[],
            events=[],
        )
        result = replay(scenario)
        self.assertEqual(result.visible_at(2), ("t1",))
        self.assertEqual(result.visible_at(5), ("t1",))
        self.assertEqual(result.visible_at(6), ())
        self.assertFalse(any(o.tick >= 6 for o in result.observations))

    def test_entry_not_alive_before_added_at(self):
        scenario = Scenario(
            name="late-add",
            thumbnails=[public_thumb("t1", "/home/alice/notes.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[CacheEntry("recent", "e1", 4, window_id="w1")],
            grants=[],
            events=[],
        )
        result = replay(scenario)
        self.assertEqual([o.tick for o in result.observations], list(range(4, 11)))


class GrantTests(unittest.TestCase):
    def _scenario(self, grants):
        return Scenario(
            name="grant-window",
            thumbnails=[
                Thumbnail("t_restricted", 320, 180, "/srv/hr/salary.png", "restricted")
            ],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t_restricted")],
            caches=[CacheEntry("switcher", "e1", 2, window_id="w1")],
            grants=grants,
            events=[],
        )

    def test_restricted_without_grant_is_hidden(self):
        result = replay(self._scenario([]))
        self.assertEqual(result.visible_at(2), ())
        self.assertEqual(result.leaks, ())
        by_tick = {o.tick: o.hidden_reason for o in result.observations}
        self.assertEqual(by_tick[2], "restricted_no_grant")
        self.assertEqual(by_tick[9], "restricted_no_grant")

    def test_restricted_visible_only_inside_grant_interval(self):
        grant = Grant("t_restricted", "s1", 3, 6)
        result = replay(self._scenario([grant]))
        self.assertEqual(result.visible_at(2), ())
        self.assertEqual(result.visible_at(3), ("t_restricted",))
        self.assertEqual(result.visible_at(5), ("t_restricted",))
        self.assertEqual(result.visible_at(6), ())
        reasons = {o.tick: o.hidden_reason for o in result.observations}
        self.assertEqual(reasons[2], "restricted_no_grant")
        self.assertEqual(reasons[6], "grant_expired")

    def test_grant_for_other_session_does_not_apply(self):
        # Bob legitimately holds a grant, but Alice is the one viewing.
        scenario = Scenario(
            name="wrong-session-grant",
            thumbnails=[
                Thumbnail("t_restricted", 320, 180, "/srv/hr/salary.png", "restricted")
            ],
            sessions=[Session("s1", "alice", 0, 10), Session("s2", "bob", 10, 20)],
            windows=[Window("w1", "s1", 1, 9, "t_restricted")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
            grants=[Grant("t_restricted", "s2", 10, 20)],
            events=[],
        )
        result = replay(scenario)
        # Alice never holds the grant, so nothing is shown to her.
        self.assertEqual(result.visible_at(2), ())
        self.assertEqual(result.visible_at(9), ())
        alice_obs = [o for o in result.observations if o.viewer_session_id == "s1"]
        self.assertTrue(alice_obs)
        self.assertTrue(all(o.hidden_reason == "restricted_no_grant" for o in alice_obs))
        # Bob's own grant does apply in Bob's session, which makes Alice's
        # thumbnail visible to Bob -> that is a cross-session leak.
        self.assertEqual(result.visible_at(10), ("t_restricted",))
        self.assertEqual(len(result.leaks), 1)
        leak = result.leaks[0]
        self.assertEqual(leak.provenance_session_id, "s1")
        self.assertEqual(leak.viewer_session_id, "s2")
        self.assertEqual(leak.first_tick, 10)

    def test_grant_interval_is_half_open(self):
        grant = Grant("t_restricted", "s1", 2, 4)
        result = replay(self._scenario([grant]))
        self.assertEqual(result.visible_at(1), ())
        self.assertEqual(result.visible_at(2), ("t_restricted",))
        self.assertEqual(result.visible_at(3), ("t_restricted",))
        self.assertEqual(result.visible_at(4), ())


if __name__ == "__main__":
    unittest.main()
