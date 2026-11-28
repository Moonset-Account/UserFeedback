"""Normal-path behaviour: a transfer that completes cleanly."""

import unittest

from device_binding import DenialReason, ReceiptKind, TransferState

from support import EngineTestCase


class TestNormalTransfer(EngineTestCase):
    def test_registered_but_unbound_refuses(self):
        b = self.build()
        b.register()
        self.deliver(b.events)
        self.assertDenied(self.DEVICE, DenialReason.NO_ACTIVE_REQUEST)

    def test_bootstrap_binding_serves_sessions(self):
        self.seed_bound_team("team-a")
        status = self.engine.snapshot(self.DEVICE)
        self.assertIsNotNone(status.current_binding)
        self.assertEqual(status.current_binding.team, "team-a")
        self.assertEqual(status.era_generation, 0)

    def test_full_transfer_moves_binding_and_era(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(
            self.engine.request_status(self.DEVICE, "t1"), TransferState.COMPLETED
        )
        self.assertEqual(self.engine.binding(self.DEVICE).team, "team-b")

    def test_binding_live_until_release_takes_effect(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        # Acceptance alone does nothing: the old binding still serves sessions.
        self.assertAllowed(self.DEVICE, "team-a")
        self.assertEqual(self.engine.snapshot(self.DEVICE).current_binding.team, "team-a")

    def test_release_takes_effect_revokes_sessions_immediately(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        self.deliver(b.events)

        # Released: nobody holds it, and acceptance is still missing.
        self.assertIsNone(self.engine.binding(self.DEVICE))
        self.assertDenied(self.DEVICE, DenialReason.MISSING_RECEIPT)

        b2 = self.build()
        b2.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b2.events)
        self.assertAllowed(self.DEVICE, "team-b")

    def test_acceptance_then_release_order_still_activates(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        self.deliver(b.events)
        self.assertAllowed(self.DEVICE, "team-b")

    def test_receipt_verdict_records_activation(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        verdicts = self.engine.explain_receipt("a1")
        self.assertEqual(len(verdicts), 1)
        self.assertTrue(verdicts[0].counted)
        self.assertTrue(verdicts[0].activated)
        # The release receipt is counted but did not itself activate.
        release = self.engine.explain_receipt("r1")[0]
        self.assertTrue(release.counted)
        self.assertFalse(release.activated)

    def test_unverified_receipt_does_not_count(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a", verified=False)
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        # A bad release never takes effect, so the old binding still serves.
        self.assertAllowed(self.DEVICE, "team-a")
        verdict = self.engine.explain_receipt("r1")[0]
        self.assertFalse(verdict.counted)
        self.assertEqual(verdict.reason, DenialReason.RECEIPT_UNVERIFIED)


if __name__ == "__main__":
    unittest.main()
