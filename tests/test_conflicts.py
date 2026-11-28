"""Concurrent transfers, conflicting receipts, and forensic explanations."""

import unittest

from device_binding import (
    DenialReason,
    DeviceEvent,
    DeviceRegistration,
    EventKind,
    ReceiptKind,
    ReceiptResult,
    TransferState,
)

from support import EngineTestCase


class TestConflicts(EngineTestCase):
    def test_two_open_requests_use_the_latest(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.request("t2", from_team="team-a", to_team="team-c")
        self.deliver(b.events)

        status = self.engine.snapshot(self.DEVICE)
        self.assertEqual(set(status.pending_requests), {"t1", "t2"})
        self.assertEqual(status.registration_generation, 0)
        # Still bound to team-a, so sessions are plainly allowed.
        self.assertAllowed(self.DEVICE, "team-a")

    def test_release_for_unknown_request_does_not_touch_binding(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.confirm("r9", ReceiptKind.RELEASE, "ghost", "op-a")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-a")
        verdict = self.engine.explain_receipt("r9")[0]
        self.assertFalse(verdict.counted)
        self.assertEqual(verdict.reason, DenialReason.UNKNOWN_REQUEST)

    def test_release_from_wrong_team_is_refused(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-b", to_team="team-c")  # wrong claimant
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-b")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-a")
        verdict = self.engine.explain_receipt("r1")[0]
        self.assertFalse(verdict.counted)
        self.assertEqual(verdict.reason, DenialReason.BINDING_CONFLICT)

    def test_second_release_receipt_supersede_is_refused(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("r2", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-b")
        verdict = self.engine.explain_receipt("r2")[0]
        self.assertFalse(verdict.counted)
        self.assertEqual(verdict.reason, DenialReason.SUPERSEDED_RECEIPT)

    def test_acceptance_with_mismatched_device_in_receipt(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")

        # Hand-craft an acceptance whose receipt names another device.
        bad = ReceiptResult(
            receipt_id="a-bad",
            kind=ReceiptKind.ACCEPTANCE,
            request_id="t1",
            operator_id="op-b",
            registration=DeviceRegistration("other-reader", 0),
            verified=True,
        )
        ev = DeviceEvent(
            seq=b.events[-1].seq + 1,
            event_id="bad-accept",
            kind=EventKind.CONFIRM,
            device_id=self.DEVICE,
            generation=0,
            receipt=bad,
        )
        self.deliver(b.events)
        self.engine.submit(ev)

        self.assertIsNone(self.engine.binding(self.DEVICE))
        # The refusal names the real cause: acceptance is missing *because* its
        # receipt named the wrong device, not merely "missing".
        self.assertDenied(self.DEVICE, DenialReason.RECEIPT_REGISTRATION_MISMATCH)
        verdict = self.engine.explain_receipt("a-bad")[0]
        self.assertEqual(verdict.reason, DenialReason.RECEIPT_REGISTRATION_MISMATCH)

    def test_same_request_id_defined_twice_keeps_first(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.request("t1", from_team="team-a", to_team="team-z")  # conflicting re-definition
        self.deliver(b.events)

        self.engine.evaluate_session(self.DEVICE)
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.OPEN)
        # Only the first definition's destination can win.
        b2 = self.build()
        b2.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b2.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b2.events)
        self.assertAllowed(self.DEVICE, "team-b")

    def test_seq_collision_raises(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        self.deliver(b.events)
        colliding = DeviceEvent(
            seq=b.events[0].seq,
            event_id="different-id",
            kind=EventKind.REGISTER,
            device_id=self.DEVICE,
            generation=0,
        )
        from device_binding import EventRejected
        with self.assertRaises(EventRejected):
            self.engine.submit(colliding)


class TestForensics(EngineTestCase):
    def test_late_old_receipt_explanation_path(self):
        """Walk the prompt's question end to end: why did it not activate?"""
        self.seed_bound_team("team-a")

        # Transfer t1 is raised but only the release arrives.
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        self.deliver(b.events)

        # Across the gap the device is re-registered as generation 1 and the
        # operator of team-b confirms on the device *before* the old
        # acceptance is merged in — no: the acceptance was signed at gen 0.
        regen = self.build()
        regen.register(generation=1)
        self.deliver(regen.events)

        late = self.build()
        late.confirm("a1-old", ReceiptKind.ACCEPTANCE, "t1", "op-b", generation=0)
        self.deliver(late.events)

        # Query the two-sided evidence.
        verdicts = self.engine.explain_receipt("a1-old")
        self.assertEqual(len(verdicts), 1)
        v = verdicts[0]
        self.assertFalse(v.counted)
        self.assertFalse(v.activated)
        self.assertEqual(v.reason, DenialReason.REGISTRATION_MISMATCH)
        self.assertIn("代数", v.detail)

        decision = self.engine.evaluate_session(self.DEVICE)
        self.assertFalse(decision.allowed)
        # The refusal points at the generation boundary, not a vague gap.
        self.assertEqual(decision.reason, DenialReason.REGISTRATION_MISMATCH)

        status = self.engine.snapshot(self.DEVICE)
        self.assertIsNone(status.current_binding)
        self.assertEqual(status.registration_generation, 1)


if __name__ == "__main__":
    unittest.main()
