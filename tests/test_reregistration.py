"""Device re-registration between transfers and stale receipts."""

import unittest

from device_binding import DenialReason, ReceiptKind

from support import EngineTestCase


class TestReRegistration(EngineTestCase):
    def test_stale_receipt_after_reregistration_does_not_activate(self):
        """The headline scenario: a late acceptance from another generation is inert."""
        self.seed_bound_team("team-a")
        b = self.build()

        # Request raised under generation 0; release from team-a signed at gen 0.
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        self.deliver(b.events)

        # Release took effect: nobody serves sessions right now.
        self.assertIsNone(self.engine.binding(self.DEVICE))
        self.assertFalse(self.engine.evaluate_session(self.DEVICE).allowed)

        # Device is re-registered as generation 1 before acceptance arrives.
        regen = self.build()
        regen.register(generation=1)
        self.deliver(regen.events)

        # A late acceptance for the *old* request arrives, signed at gen 0.
        late = self.build()
        late.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b", generation=0)
        self.deliver(late.events)

        status = self.engine.snapshot(self.DEVICE)
        self.assertEqual(status.registration_generation, 1)
        self.assertFalse(status.allow_session)
        self.assertIsNone(status.current_binding)

        verdict = self.engine.explain_receipt("a1")[0]
        self.assertFalse(verdict.counted)
        self.assertFalse(verdict.activated)
        self.assertEqual(verdict.reason, DenialReason.REGISTRATION_MISMATCH)

    def test_new_generation_needs_its_own_request_and_receipts(self):
        self.seed_bound_team("team-a")
        # Old request from gen 0 with a release.
        old = self.build()
        old.request("t1", from_team="team-a", to_team="team-b")
        old.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        self.deliver(old.events)
        self.assertIsNone(self.engine.binding(self.DEVICE))

        # Device re-registered to gen 1, new request at gen 1, both receipts.
        new = self.build()
        new.register(generation=1)
        new.request("t2", from_team="team-b", to_team="team-c", generation=1)
        new.confirm("r2", ReceiptKind.RELEASE, "t2", "op-b", generation=1)
        new.confirm("a2", ReceiptKind.ACCEPTANCE, "t2", "op-c", generation=1)
        self.deliver(new.events)

        self.assertAllowed(self.DEVICE, "team-c")
        binding = self.engine.binding(self.DEVICE)
        self.assertEqual(binding.generation, 1)

    def test_old_generation_release_cannot_tear_down_new_binding(self):
        self.seed_bound_team("team-a")
        new = self.build()
        new.register(generation=1)
        new.request("t2", from_team="team-a", to_team="team-b", generation=1)
        new.confirm("r2", ReceiptKind.RELEASE, "t2", "op-a", generation=1)
        new.confirm("a2", ReceiptKind.ACCEPTANCE, "t2", "op-b", generation=1)
        self.deliver(new.events)
        self.assertAllowed(self.DEVICE, "team-b")

        # A stale gen-0 request + release must not revoke the gen-1 binding.
        stale = self.build()
        stale.request("t1", from_team="team-b", to_team="team-x", generation=0)
        stale.confirm("r1", ReceiptKind.RELEASE, "t1", "op-b", generation=0)
        self.deliver(stale.events)

        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(self.engine.binding(self.DEVICE).generation, 1)

    def test_duplicate_registration_is_idempotent(self):
        self.seed_bound_team("team-a")
        before = self.engine.snapshot(self.DEVICE)
        again = self.build()
        again.register(generation=0)
        self.deliver(again.events)
        after = self.engine.snapshot(self.DEVICE)
        self.assertEqual(before.current_binding, after.current_binding)
        self.assertEqual(after.registration_generation, 0)


if __name__ == "__main__":
    unittest.main()
