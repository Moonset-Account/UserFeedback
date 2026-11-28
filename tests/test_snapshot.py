"""Point-in-time snapshots and session-era reconstruction."""

import unittest

from device_binding import DenialReason, ReceiptKind, TransferState

from support import EngineTestCase


class TestSnapshots(EngineTestCase):
    def _timeline(self):
        """Build a stream and return the seq of each milestone."""
        self.seed_bound_team("team-a")           # seqs 0..3 -> bound to team-a
        marks = {"bound_a": 3}

        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")      # 4
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")          # 5
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")       # 6
        marks["requested"] = 4
        marks["released"] = 5
        marks["activated"] = 6
        self.deliver(b.events)
        return marks

    def test_snapshot_at_each_milestone(self):
        marks = self._timeline()

        at_bound = self.engine.snapshot(self.DEVICE, at_seq=marks["bound_a"])
        self.assertEqual(at_bound.current_binding.team, "team-a")
        self.assertTrue(at_bound.allow_session)

        at_requested = self.engine.snapshot(self.DEVICE, at_seq=marks["requested"])
        self.assertEqual(at_requested.current_binding.team, "team-a")
        self.assertTrue(at_requested.allow_session)
        self.assertEqual(at_requested.pending_requests, ("t1",))

        at_released = self.engine.snapshot(self.DEVICE, at_seq=marks["released"])
        self.assertIsNone(at_released.current_binding)
        self.assertFalse(at_released.allow_session)
        self.assertEqual(at_released.latest_decision.reason, DenialReason.MISSING_RECEIPT)

        at_activated = self.engine.snapshot(self.DEVICE, at_seq=marks["activated"])
        self.assertEqual(at_activated.current_binding.team, "team-b")
        self.assertTrue(at_activated.allow_session)

    def test_snapshot_is_stable_as_more_events_arrive(self):
        marks = self._timeline()
        before = self.engine.snapshot(self.DEVICE, at_seq=marks["released"])

        # Push an unrelated later transfer.
        b = self.build()
        b.request("t2", from_team="team-b", to_team="team-c")
        b.confirm("r2", ReceiptKind.RELEASE, "t2", "op-b")
        b.confirm("a2", ReceiptKind.ACCEPTANCE, "t2", "op-c")
        self.deliver(b.events)

        after = self.engine.snapshot(self.DEVICE, at_seq=marks["released"])
        self.assertEqual(before, after)
        self.assertAllowed(self.DEVICE, "team-c")

    def test_era_generation_tracks_registration(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.register(generation=1)
        b.request("t2", from_team="team-a", to_team="team-b", generation=1)
        b.confirm("r2", ReceiptKind.RELEASE, "t2", "op-a", generation=1)
        b.confirm("a2", ReceiptKind.ACCEPTANCE, "t2", "op-b", generation=1)
        self.deliver(b.events)

        result = self.engine.evaluate_session(self.DEVICE)
        self.assertTrue(result.allowed)
        self.assertEqual(result.era_generation, 1)

    def test_snapshot_before_gap_raises(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        request_ev, release_ev = b.events
        # Only deliver seq 5 (release); seq 4 (request) is missing.
        self.engine.submit(release_ev)

        from device_binding import IncompleteHistory
        with self.assertRaises(IncompleteHistory) as ctx:
            self.engine.snapshot(self.DEVICE, at_seq=5)
        self.assertEqual(ctx.exception.missing, [4])

    def test_snapshot_of_unknown_device_raises(self):
        from device_binding import UnknownDevice
        b = self.build()
        b.register()
        self.deliver(b.events)
        with self.assertRaises(UnknownDevice):
            self.engine.snapshot("nonexistent")

    def test_multiple_transfers_epochs(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        b.request("t2", from_team="team-b", to_team="team-c")
        b.confirm("r2", ReceiptKind.RELEASE, "t2", "op-b")
        b.confirm("a2", ReceiptKind.ACCEPTANCE, "t2", "op-c")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-c")
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.COMPLETED)
        self.assertEqual(self.engine.request_status(self.DEVICE, "t2"),
                         TransferState.COMPLETED)


if __name__ == "__main__":
    unittest.main()
