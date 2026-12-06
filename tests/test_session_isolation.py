"""The same user may start another login; receipts must stay session-scoped."""

import unittest

from federated_logout import (
    ChannelKind,
    LeafParticipation,
    LoginParticipation,
    LogoutCoordinator,
    ManualClock,
    Receipt,
    ReceiptKind,
    ReceiptOutcome,
    SystemChannelPolicy,
    HopState,
)


def policy():
    return [SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL], timeout_seconds=10)]


class SessionIsolationTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock(0.0)
        self.coord = LogoutCoordinator(clock=self.clock)
        # Same user, two distinct SSO logins at different times, opening
        # distinct concrete sessions in the same business system.
        self.login_a = LoginParticipation(
            sso_session_id="sso-A", user_id="u-1", opened_at=0.0,
            leaves=[LeafParticipation("leaf-A-crm", "crm")],
        )
        self.login_b = LoginParticipation(
            sso_session_id="sso-B", user_id="u-1", opened_at=100.0,
            leaves=[LeafParticipation("leaf-B-crm", "crm")],
        )
        self.coord.start(self.login_a, policy())
        self.coord.start(self.login_b, policy())
        self.coord.dispatch_pending("sso-A")
        self.coord.dispatch_pending("sso-B")

    def test_receipts_settle_each_login_independently(self):
        res_a = self.coord.apply_receipt(
            Receipt(
                receipt_id="r-A", sso_session_id="sso-A",
                leaf_session_id="leaf-A-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
                received_at=5.0, user_id="u-1",
                hop_id="leaf-A-crm:direct_backchannel",
            )
        )
        self.assertEqual(res_a.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(self.coord.report("sso-A").is_complete)

        report_b = self.coord.report("sso-B")
        self.assertFalse(report_b.is_complete)
        self.assertEqual([w.leaf_session_id for w in report_b.waiting], ["leaf-B-crm"])
        self.assertIs(report_b.waiting[0].state, HopState.IN_FLIGHT)

        res_b = self.coord.apply_receipt(
            Receipt(
                receipt_id="r-B", sso_session_id="sso-B",
                leaf_session_id="leaf-B-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
                received_at=105.0, user_id="u-1",
                hop_id="leaf-B-crm:direct_backchannel",
            )
        )
        self.assertTrue(res_b.campaign_complete)
        self.assertTrue(self.coord.report("sso-B").is_complete)
        # Campaign A was not touched by B's receipt.
        self.assertEqual(
            self.coord.report("sso-A").settled_leaf_ids, ("leaf-A-crm",)
        )

    def test_cross_login_leaf_correlation_is_rejected(self):
        # Receipt carries B's campaign but A's leaf session id.
        cross_b_to_a = Receipt(
            receipt_id="x-1", sso_session_id="sso-B",
            leaf_session_id="leaf-A-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
            received_at=101.0, hop_id="leaf-A-crm:direct_backchannel",
        )
        self.assertEqual(
            self.coord.apply_receipt(cross_b_to_a).outcome,
            ReceiptOutcome.REJECTED_UNKNOWN_LEAF,
        )

        # Receipt carries A's campaign but B's leaf session id.
        cross_a_to_b = Receipt(
            receipt_id="x-2", sso_session_id="sso-A",
            leaf_session_id="leaf-B-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
            received_at=101.0, hop_id="leaf-B-crm:direct_backchannel",
        )
        self.assertEqual(
            self.coord.apply_receipt(cross_a_to_b).outcome,
            ReceiptOutcome.REJECTED_UNKNOWN_LEAF,
        )

        # Unknown SSO login entirely.
        unknown_campaign = Receipt(
            receipt_id="x-3", sso_session_id="sso-OTHER",
            leaf_session_id="leaf-A-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
            received_at=101.0,
        )
        self.assertEqual(
            self.coord.apply_receipt(unknown_campaign).outcome,
            ReceiptOutcome.REJECTED_UNKNOWN_CAMPAIGN,
        )

        # Same user id in the receipt but a mismatched user on the campaign
        # is a defensive correlation failure.
        user_mismatch = Receipt(
            receipt_id="x-4", sso_session_id="sso-A",
            leaf_session_id="leaf-A-crm", kind=ReceiptKind.COMPLETE_RECEIPT,
            received_at=101.0, user_id="u-SOMEONE-ELSE",
            hop_id="leaf-A-crm:direct_backchannel",
        )
        self.assertEqual(
            self.coord.apply_receipt(user_mismatch).outcome,
            ReceiptOutcome.REJECTED_USER_MISMATCH,
        )

        # Neither campaign moved.
        self.assertEqual(
            [w.state for w in self.coord.report("sso-A").waiting],
            [HopState.IN_FLIGHT],
        )
        self.assertEqual(
            [w.state for w in self.coord.report("sso-B").waiting],
            [HopState.IN_FLIGHT],
        )

    def test_interleaved_events_between_two_logins(self):
        events = [
            Receipt("i1", "sso-A", "leaf-A-crm", ReceiptKind.COMPLETE_RECEIPT,
                    1.0, hop_id="leaf-A-crm:direct_backchannel"),
            Receipt("i2", "sso-B", "leaf-B-crm", ReceiptKind.DELIVERY_ACK,
                    2.0, hop_id="leaf-B-crm:direct_backchannel"),
            Receipt("i3", "sso-A", "leaf-A-crm", ReceiptKind.DELIVERY_ACK,
                    3.0, hop_id="leaf-A-crm:direct_backchannel"),  # duplicate-ish weak event, new id
            Receipt("i4", "sso-B", "leaf-B-crm", ReceiptKind.COMPLETE_RECEIPT,
                    4.0, hop_id="leaf-B-crm:direct_backchannel"),
        ]
        outcomes = [self.coord.apply_receipt(e).outcome for e in events]
        self.assertEqual(
            [o.value for o in outcomes],
            [
                "accepted_settled",
                "accepted_notified",
                "accepted_notified",  # A already settled: ack recorded, no harm
                "accepted_settled",
            ],
        )
        self.assertTrue(self.coord.report("sso-A").is_complete)
        self.assertTrue(self.coord.report("sso-B").is_complete)

    def test_second_login_survives_first_campaign_completion(self):
        # Complete A fully.
        self.coord.apply_receipt(
            Receipt("a1", "sso-A", "leaf-A-crm", ReceiptKind.COMPLETE_RECEIPT,
                    1.0, hop_id="leaf-A-crm:direct_backchannel")
        )
        self.assertTrue(self.coord.report("sso-A").is_complete)
        # B's deadline clock is independent-ish: advance the shared clock
        # past B's deadline and retry; B must still be coordable.
        self.clock.advance(200)
        timeout = self.coord.advance("sso-B")
        self.assertEqual(len(timeout.newly_timed_out), 1)
        retry = self.coord.retry_missing("sso-B")
        self.assertEqual(len(retry.dispatches), 1)
        self.assertEqual(retry.dispatches[0].attempt, 2)
        self.coord.apply_receipt(
            Receipt("b2", "sso-B", "leaf-B-crm", ReceiptKind.COMPLETE_RECEIPT,
                    300.0, hop_id="leaf-B-crm:direct_backchannel")
        )
        self.assertTrue(self.coord.report("sso-B").is_complete)


if __name__ == "__main__":
    unittest.main()
