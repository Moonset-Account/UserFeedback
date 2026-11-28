"""Cancellation of a transfer and reopening the withdrawn request."""

import unittest

from device_binding import DenialReason, ReceiptKind, TransferState

from support import EngineTestCase


class TestCancelAndReopen(EngineTestCase):
    def test_cancel_before_release_keeps_binding(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.cancel("t1")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-a")
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.CANCELLED)

    def test_cancel_after_release_does_not_restore_binding(self):
        """Once a release has taken effect, cancellation cannot undo it."""
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.cancel("t1")
        self.deliver(b.events)

        self.assertIsNone(self.engine.binding(self.DEVICE))
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.OPEN)
        self.assertDenied(self.DEVICE, DenialReason.MISSING_RECEIPT)

    def test_receipt_arriving_after_cancel_is_inert(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.cancel("t1")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-a")
        verdict = self.engine.explain_receipt("a1")[0]
        self.assertFalse(verdict.counted)
        self.assertEqual(verdict.reason, DenialReason.REQUEST_CANCELLED)

    def test_reopen_requires_fresh_receipts(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")   # counted
        b.cancel("t1")                                           # consent withdrawn
        b.reopen("t1")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")       # new release
        self.deliver(b.events)

        # Acceptance from before the withdrawal must not survive the reopen.
        self.assertIsNone(self.engine.binding(self.DEVICE))
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.REOPENED)
        self.assertDenied(self.DEVICE, DenialReason.MISSING_RECEIPT)

        # A fresh acceptance under the reopened request does activate.
        b2 = self.build()
        b2.confirm("a2", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b2.events)
        self.assertAllowed(self.DEVICE, "team-b")

    def test_reopen_with_both_fresh_receipts_completes(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.cancel("t1")
        b.reopen("t1")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.COMPLETED)

    def test_reopen_of_unknown_or_open_request_is_noop(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.reopen("never-existed")
        b.request("t1", from_team="team-a", to_team="team-b")
        b.reopen("t1")  # open, not cancelled: no effect
        self.deliver(b.events)

        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.OPEN)
        self.assertAllowed(self.DEVICE, "team-a")

    def test_cancel_after_completion_is_noop(self):
        self.seed_bound_team("team-a")
        b = self.build()
        b.request("t1", from_team="team-a", to_team="team-b")
        b.confirm("r1", ReceiptKind.RELEASE, "t1", "op-a")
        b.confirm("a1", ReceiptKind.ACCEPTANCE, "t1", "op-b")
        b.cancel("t1")
        self.deliver(b.events)

        self.assertAllowed(self.DEVICE, "team-b")
        self.assertEqual(self.engine.request_status(self.DEVICE, "t1"),
                         TransferState.COMPLETED)


if __name__ == "__main__":
    unittest.main()
