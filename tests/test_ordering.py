"""Out-of-order arrival and re-delivery of events."""

import unittest

from device_binding import DenialReason, DeviceEvent, EventKind, ReceiptKind

from support import EngineTestCase


class TestOutOfOrder(EngineTestCase):
    def _transfer(self, request="t1", release="r1", accept="a1",
                  from_team="team-a", to_team="team-b"):
        b = self.build()
        b.request(request, from_team=from_team, to_team=to_team)
        b.confirm(release, ReceiptKind.RELEASE, request, "op-a")
        b.confirm(accept, ReceiptKind.ACCEPTANCE, request, "op-b")
        return b.events

    def test_reverse_delivery_gives_same_result(self):
        self.seed_bound_team("team-a")
        start = self._seq
        events = self._transfer()

        for ev in reversed(events):
            self.assertTrue(self.engine.submit(ev).accepted)

        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(self.engine.applied_seqs, list(range(start + 3)))

    def test_events_wait_for_gap(self):
        self.seed_bound_team("team-a")
        start = self._seq
        request_ev, release_ev, accept_ev = self._transfer()

        r = self.engine.submit(accept_ev)
        self.assertTrue(r.buffered)
        self.assertFalse(r.applied)
        self.assertEqual(self.engine.buffered_seqs, [start + 2])

        self.engine.submit(request_ev)
        self.assertEqual(self.engine.buffered_seqs, [start + 2])
        self.engine.submit(release_ev)

        self.assertEqual(self.engine.buffered_seqs, [])
        self.assertEqual(self.engine.missing_seqs, [])
        self.assertAllowed(self.DEVICE, "team-b")

    def test_missing_seq_reported(self):
        self.seed_bound_team("team-a")
        start = self._seq
        request_ev, release_ev, accept_ev = self._transfer()

        self.engine.submit(accept_ev)
        self.engine.submit(release_ev)  # release lands, request still missing
        self.assertEqual(self.engine.missing_seqs, [start])
        # Nothing was released: the stale binding still serves sessions.
        self.assertAllowed(self.DEVICE, "team-a")

    def test_duplicate_delivery_is_deduplicated(self):
        self.seed_bound_team("team-a")
        events = self._transfer()
        self.deliver(events)

        before = self.engine.snapshot(self.DEVICE)
        for ev in events:
            dup = self.engine.submit(ev)
            self.assertTrue(dup.duplicate)
            self.assertFalse(dup.applied)
            self.assertEqual(dup.reason, DenialReason.DUPLICATE_EVENT)

        after = self.engine.snapshot(self.DEVICE)
        self.assertEqual(before.current_binding, after.current_binding)
        self.assertEqual(before.era_generation, after.era_generation)
        self.assertEqual(len(self.engine.explain_receipt("a1")), 1)

    def test_same_receipt_under_new_event_id_not_counted_twice(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        accept = b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        replay = DeviceEvent(
            seq=self._seq,
            event_id="replayed-a1",
            kind=EventKind.CONFIRM,
            device_id=self.DEVICE,
            generation=0,
            receipt=accept.receipt,
        )
        result = self.engine.submit(replay)
        self.assertTrue(result.applied)
        self.assertFalse(result.verdict.counted)
        self.assertIn(result.verdict.reason,
                      (DenialReason.REQUEST_COMPLETED, DenialReason.DUPLICATE_RECEIPT))

        verdicts = self.engine.explain_receipt("a1")
        self.assertEqual(len(verdicts), 2)
        self.assertAllowed(self.DEVICE, "team-b")

    def test_out_of_order_matches_in_order_outcome(self):
        """Delivering the same stream in two orders must agree on the end state."""
        self.seed_bound_team("team-a")
        events = self._transfer()

        for ev in (events[1], events[2], events[0]):  # rot-1 order, still contiguous
            self.engine.submit(ev)
        self.assertEqual(self.engine.buffered_seqs, [])
        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(self.engine.snapshot(self.DEVICE).era_generation, 0)


if __name__ == "__main__":
    unittest.main()
