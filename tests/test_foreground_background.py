"""Foreground-confirmation branches vs background sign-offs."""

import unittest

from federated_logout import (
    ChannelKind,
    ConfirmationKind,
    HopState,
    LeafParticipation,
    LoginParticipation,
    LogoutCoordinator,
    ManualClock,
    Receipt,
    ReceiptKind,
    ReceiptOutcome,
    SystemChannelPolicy,
)

FRONT_HOP = "leaf-wiki:frontchannel_browser"
DIRECT_HOP = "leaf-wiki:direct_backchannel"


class ForegroundBackgroundTests(unittest.TestCase):
    def test_background_signoff_on_foreground_branch_only_notifies(self):
        clock = ManualClock(0.0)
        coord = LogoutCoordinator(clock=clock)
        participation = LoginParticipation(
            sso_session_id="sso-1", user_id="u-1",
            leaves=[LeafParticipation("leaf-wiki", "wiki")],
        )
        policies = [
            SystemChannelPolicy(
                "wiki", [ChannelKind.FRONTCHANNEL_BROWSER], timeout_seconds=10
            )
        ]
        coord.start(participation, policies)
        coord.dispatch_pending("sso-1")

        ack = Receipt(
            receipt_id="ack-1",
            sso_session_id="sso-1",
            leaf_session_id="leaf-wiki",
            kind=ReceiptKind.DELIVERY_ACK,
            received_at=2.0,
            hop_id=FRONT_HOP,
            detail="backend gateway signed for the front-channel notification",
        )
        result = coord.apply_receipt(ack)
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_NOTIFIED)
        self.assertEqual(result.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)
        self.assertFalse(result.leaf_settled)
        self.assertFalse(result.campaign_complete)

        report = coord.report("sso-1")
        self.assertFalse(report.is_complete)
        self.assertEqual(len(report.waiting), 1)
        item = report.waiting[0]
        self.assertEqual(item.hop_id, FRONT_HOP)
        self.assertIs(item.channel, ChannelKind.FRONTCHANNEL_BROWSER)
        self.assertEqual(item.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)
        self.assertIs(item.state, HopState.NOTIFIED)
        self.assertTrue(item.notification_delivered)
        self.assertIs(item.last_receipt_kind, ReceiptKind.DELIVERY_ACK)
        self.assertEqual(item.last_receipt_id, "ack-1")

    def test_foreground_confirmation_settles_the_branch(self):
        clock = ManualClock(0.0)
        coord = LogoutCoordinator(clock=clock)
        coord.start(
            LoginParticipation(
                "sso-1", "u-1", [LeafParticipation("leaf-wiki", "wiki")]
            ),
            [SystemChannelPolicy("wiki", [ChannelKind.FRONTCHANNEL_BROWSER])],
        )
        coord.dispatch_pending("sso-1")
        coord.apply_receipt(
            Receipt("ack", "sso-1", "leaf-wiki", ReceiptKind.DELIVERY_ACK,
                    1.0, hop_id=FRONT_HOP)
        )
        confirm = Receipt(
            receipt_id="fg-1",
            sso_session_id="sso-1",
            leaf_session_id="leaf-wiki",
            kind=ReceiptKind.FOREGROUND_CONFIRM,
            received_at=4.0,
            hop_id=FRONT_HOP,
            proof={"browser_foreground": True, "user_clicked_confirm": True},
        )
        result = coord.apply_receipt(confirm)
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertIsNone(result.awaiting)
        self.assertTrue(coord.report("sso-1").is_complete)

    def test_backchannel_grade_receipt_on_foreground_requirement_is_insufficient(self):
        # Defensive matrix check: a complete back-channel style receipt
        # attributed to a branch that mandates foreground confirmation does
        # not close that branch.
        coord = LogoutCoordinator(clock=ManualClock())
        coord.start(
            LoginParticipation(
                "sso-1", "u-1", [LeafParticipation("leaf-wiki", "wiki")]
            ),
            [SystemChannelPolicy("wiki", [ChannelKind.FRONTCHANNEL_BROWSER])],
        )
        coord.dispatch_pending("sso-1")
        result = coord.apply_receipt(
            Receipt(
                "complete-on-front", "sso-1", "leaf-wiki",
                ReceiptKind.COMPLETE_RECEIPT, 3.0, hop_id=FRONT_HOP,
            )
        )
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_NOTIFIED)
        self.assertEqual(result.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)
        item = coord.waiting("sso-1")[0]
        self.assertIs(item.state, HopState.NOTIFIED)
        self.assertEqual(item.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)

        # The genuine foreground event then settles it.
        settled = coord.apply_receipt(
            Receipt("fg", "sso-1", "leaf-wiki", ReceiptKind.FOREGROUND_CONFIRM,
                    5.0, hop_id=FRONT_HOP)
        )
        self.assertEqual(settled.outcome, ReceiptOutcome.ACCEPTED_SETTLED)

    def test_mixed_routes_background_ack_on_front_cannot_replace_other_route(self):
        # The system accepts both the browser front channel and a direct
        # back channel.  The front branch's background sign-off is weak;
        # the leaf is only settled by a sufficient receipt on some route.
        coord = LogoutCoordinator(clock=ManualClock())
        coord.start(
            LoginParticipation(
                "sso-1", "u-1", [LeafParticipation("leaf-wiki", "wiki")]
            ),
            [
                SystemChannelPolicy(
                    "wiki",
                    [ChannelKind.FRONTCHANNEL_BROWSER, ChannelKind.DIRECT_BACKCHANNEL],
                    timeout_seconds=10,
                )
            ],
        )
        dispatches = coord.dispatch_pending("sso-1")
        self.assertEqual({d.hop_id for d in dispatches}, {FRONT_HOP, DIRECT_HOP})

        ack = coord.apply_receipt(
            Receipt("ack-front", "sso-1", "leaf-wiki", ReceiptKind.DELIVERY_ACK,
                    2.0, hop_id=FRONT_HOP)
        )
        self.assertEqual(ack.outcome, ReceiptOutcome.ACCEPTED_NOTIFIED)

        waiting = {w.hop_id: w for w in coord.waiting("sso-1")}
        self.assertEqual(
            waiting[FRONT_HOP].awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION
        )
        self.assertEqual(
            waiting[DIRECT_HOP].awaiting, ConfirmationKind.COMPLETE_RECEIPT
        )
        self.assertFalse(coord.report("sso-1").is_complete)

        # Complete receipt on the direct route satisfies the leaf.
        settled = coord.apply_receipt(
            Receipt("direct-ok", "sso-1", "leaf-wiki",
                    ReceiptKind.COMPLETE_RECEIPT, 5.0, hop_id=DIRECT_HOP)
        )
        self.assertEqual(settled.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(coord.report("sso-1").is_complete)

        # The foreground hop is superseded by the leaf-level settlement.
        campaign = coord._campaigns["sso-1"]
        front_hop = campaign.leaves["leaf-wiki"].hops[FRONT_HOP]
        self.assertIs(front_hop.state, HopState.SUPERSEDED)
        self.assertIn("direct_backchannel", front_hop.superseded_reason)


if __name__ == "__main__":
    unittest.main()
