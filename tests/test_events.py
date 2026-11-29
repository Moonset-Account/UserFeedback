"""Late thumbnail arrival, file rename and lock-screen interleavings."""

from __future__ import annotations

import unittest

from _helpers import (
    CacheEntry,
    LockScreen,
    Redact,
    Rename,
    Scenario,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
    Window,
    public_thumb,
    restricted_thumb,
)
from thumbaudit import Grant, replay


class LateArrivalTests(unittest.TestCase):
    def _scenario(self, arrival_at, *, evicted_at=None):
        return Scenario(
            name="late-arrival",
            thumbnails=[public_thumb("t1", "/home/alice/shot.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9)],  # no thumbnail at open time
            caches=[
                CacheEntry(
                    "switcher", "e1", 2, window_id="w1", evicted_at=evicted_at
                )
            ],
            grants=[],
            events=[ThumbnailArrival(arrival_at, "w1", "t1")],
        )

    def test_window_cache_dormant_until_thumbnail_arrives(self):
        result = replay(self._scenario(5))
        by_tick = {o.tick: o for o in result.observations}
        self.assertFalse(by_tick[2].visible)
        self.assertFalse(by_tick[4].visible)
        self.assertEqual(by_tick[2].hidden_reason, "no_thumbnail")
        self.assertTrue(by_tick[5].visible)
        self.assertEqual(by_tick[5].thumbnail_id, "t1")
        self.assertEqual(result.visible_at(4), ())
        self.assertEqual(result.visible_at(5), ("t1",))
        self.assertEqual(result.leaks, ())

    def test_arrival_after_eviction_never_appears(self):
        result = replay(self._scenario(6, evicted_at=5))
        self.assertEqual(result.visible_at(4), ())
        self.assertEqual(result.visible_at(5), ())
        self.assertEqual(result.observations[-1].tick, 4)
        self.assertFalse(any(o.visible for o in result.observations))

    def test_arrival_before_entry_added_is_still_seen_later(self):
        scenario = Scenario(
            name="arrival-then-entry",
            thumbnails=[public_thumb("t1", "/home/alice/shot.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9)],
            caches=[CacheEntry("recent", "e1", 5, window_id="w1")],
            grants=[],
            events=[ThumbnailArrival(3, "w1", "t1")],
        )
        result = replay(scenario)
        self.assertEqual(result.visible_at(4), ())
        self.assertEqual(result.visible_at(5), ("t1",))

    def test_late_arrival_crosses_logout_boundary(self):
        # The thumbnail lands mid-Bob session; the provenance is still Alice's
        # window/session, so it is a cross-session leak from tick 5 onward.
        scenario = Scenario(
            name="late-arrival-leak",
            thumbnails=[public_thumb("t1", "/home/alice/shot.png")],
            sessions=[Session("s_alice", "alice", 0, 4), Session("s_bob", "bob", 4, 12)],
            windows=[Window("w1", "s_alice", 1, 6)],
            caches=[CacheEntry("switcher", "e1", 2, window_id="w1")],
            grants=[],
            events=[ThumbnailArrival(5, "w1", "t1")],
        )
        result = replay(scenario)
        # No thumbnail before the arrival, so ticks 2-4 are hidden, not leaked.
        self.assertEqual(result.visible_at(3), ())
        self.assertEqual(result.visible_at(4), ())
        self.assertEqual(result.visible_at(5), ("t1",))
        self.assertEqual(len(result.leaks), 1)
        self.assertEqual(result.leaks[0].first_tick, 5)
        self.assertEqual(result.leaks[0].provenance_session_id, "s_alice")
        self.assertEqual(result.leaks[0].viewer_session_id, "s_bob")


class RenameTests(unittest.TestCase):
    def test_rename_updates_source_but_not_identity(self):
        scenario = Scenario(
            name="rename",
            thumbnails=[public_thumb("t1", "/home/alice/draft.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
            grants=[],
            events=[Rename(5, "t1", "/home/alice/final.png")],
        )
        result = replay(scenario)
        by_tick = {o.tick: o for o in result.observations}
        self.assertEqual(by_tick[4].source, "/home/alice/draft.png")
        self.assertEqual(by_tick[5].source, "/home/alice/final.png")
        self.assertEqual(by_tick[5].thumbnail_id, "t1")
        self.assertEqual(result.leaks, ())

    def test_rename_does_not_rescue_cross_session_leak(self):
        scenario = Scenario(
            name="rename-leak",
            thumbnails=[public_thumb("t1", "/home/alice/draft.png")],
            sessions=[Session("s_alice", "alice", 0, 4), Session("s_bob", "bob", 4, 10)],
            windows=[Window("w1", "s_alice", 1, 5, "t1")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
            grants=[],
            events=[Rename(4, "t1", "/home/alice/final.png")],
        )
        result = replay(scenario)
        self.assertEqual(len(result.leaks), 1)
        # Renaming changes the path only; the leak still starts at tick 4.
        self.assertEqual(result.leaks[0].first_tick, 4)
        self.assertEqual(result.at(4)[0].source, "/home/alice/final.png")


    def test_rename_of_redacted_replacement_is_reported(self):
        # Renaming the replacement must show up in the source field, which is
        # resolved from the thumbnail on display rather than the origin.
        scenario = Scenario(
            name="rename-replacement",
            thumbnails=[
                public_thumb("t1", "/home/alice/draft.png"),
                Thumbnail(
                    "t1_blur",
                    16,
                    16,
                    "/home/alice/draft-blur.png",
                    sensitivity="public",
                    redacted=True,
                    redacted_from="t1",
                ),
            ],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
            grants=[],
            events=[
                Redact(4, "t1", "t1_blur"),
                Rename(6, "t1_blur", "/home/alice/draft-blur-v2.png"),
            ],
        )
        result = replay(scenario)
        by_tick = {o.tick: o for o in result.observations}
        self.assertEqual(by_tick[5].source, "/home/alice/draft-blur.png")
        self.assertEqual(by_tick[6].source, "/home/alice/draft-blur-v2.png")
        self.assertEqual(by_tick[6].thumbnail_id, "t1_blur")


class LockScreenTests(unittest.TestCase):
    def _scenario(self, events):
        return Scenario(
            name="lock-screen",
            thumbnails=[public_thumb("t1", "/home/alice/shot.png")],
            sessions=[Session("s1", "alice", 0, 10)],
            windows=[Window("w1", "s1", 1, 9, "t1")],
            caches=[CacheEntry("switcher", "e1", 2, window_id="w1")],
            grants=[],
            events=events,
        )

    def test_lock_hides_and_unlock_restores(self):
        result = replay(self._scenario([LockScreen(4), UnlockScreen(7)]))
        by_tick = {o.tick: o for o in result.observations}
        self.assertTrue(by_tick[3].visible)
        self.assertFalse(by_tick[4].visible)
        self.assertEqual(by_tick[4].hidden_reason, "screen_locked")
        self.assertFalse(by_tick[6].visible)
        self.assertTrue(by_tick[7].visible)
        # Locking the screen cannot create a leak.
        self.assertEqual(result.leaks, ())

    def test_lock_still_open_at_end_of_replay(self):
        result = replay(self._scenario([LockScreen(5)]))
        self.assertTrue(any(o.visible for o in result.observations if o.tick < 5))
        self.assertFalse(any(o.visible for o in result.observations if o.tick >= 5))

    def test_lock_suppresses_leak_detection_while_locked(self):
        scenario = Scenario(
            name="locked-leak",
            thumbnails=[public_thumb("t1", "/home/alice/shot.png")],
            sessions=[Session("s_alice", "alice", 0, 4), Session("s_bob", "bob", 4, 12)],
            windows=[Window("w1", "s_alice", 1, 5, "t1")],
            caches=[CacheEntry("recent", "e1", 2, window_id="w1")],
            grants=[],
            events=[LockScreen(4), UnlockScreen(8)],
        )
        result = replay(scenario)
        self.assertEqual(result.visible_at(4), ())
        self.assertEqual(result.visible_at(7), ())
        self.assertEqual(len(result.leaks), 1)
        self.assertEqual(result.leaks[0].first_tick, 8)
        self.assertEqual(result.leaks[0].ticks, tuple(range(8, 12)))


class RestrictedAcrossUsersTests(unittest.TestCase):
    def test_other_permitted_thumbnail_still_shows_after_user_switch(self):
        # Alice's restricted thumbnail is cleared by redaction at the switch.
        # Bob's own restricted thumbnail is granted to Bob and must remain
        # displayable after the user switch: the auditor must not over-hide.
        scenario = Scenario(
            name="user-switch-grants",
            thumbnails=[
                restricted_thumb("t_alice_hr", "/home/alice/hr.pdf"),
                Thumbnail(
                    "t_alice_hr_blur",
                    16,
                    16,
                    "/home/alice/hr.pdf",
                    sensitivity="public",
                    redacted=True,
                    redacted_from="t_alice_hr",
                ),
                restricted_thumb("t_bob_hr", "/home/bob/hr.pdf"),
            ],
            sessions=[
                Session("s_alice", "alice", 0, 6),
                Session("s_bob", "bob", 6, 20),
            ],
            windows=[
                Window("w_alice", "s_alice", 1, 5, "t_alice_hr"),
                Window("w_bob", "s_bob", 7, 15, "t_bob_hr"),
            ],
            caches=[
                CacheEntry("switcher", "alice", 2, window_id="w_alice"),
                CacheEntry("switcher", "bob", 8, window_id="w_bob"),
            ],
            grants=[Grant("t_bob_hr", "s_bob", 7, 15)],
            events=[Redact(6, "t_alice_hr", "t_alice_hr_blur")],
        )
        result = replay(scenario)
        bob_view_of_alice = {
            o.thumbnail_id
            for o in result.observations
            if o.entry_id == "alice"
            and o.viewer_session_id == "s_bob"
            and o.visible
            and not o.redacted
        }
        self.assertEqual(bob_view_of_alice, set())
        # Bob's granted thumbnail is visible to Bob exactly during the grant;
        # Alice's entry now shows only its public de-sensitised replacement.
        self.assertEqual(result.visible_at(8), ("t_alice_hr_blur", "t_bob_hr"))
        self.assertEqual(result.visible_at(14), ("t_alice_hr_blur", "t_bob_hr"))
        self.assertEqual(result.visible_at(15), ("t_alice_hr_blur",))
        self.assertEqual(result.leaks, ())


if __name__ == "__main__":
    unittest.main()
