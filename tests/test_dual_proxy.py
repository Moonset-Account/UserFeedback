"""Same leaf session reachable through two upstream proxies.

Either complete valid proxy receipt may satisfy the leaf, but a receipt for
one leaf can never testify for another leaf.
"""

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

LEAF_1 = "leaf-hr-1"
LEAF_2 = "leaf-hr-2"
HOP_1_A = f"{LEAF_1}:proxy_backchannel:proxy-a"
HOP_1_B = f"{LEAF_1}:proxy_backchannel:proxy-b"
HOP_2_A = f"{LEAF_2}:proxy_backchannel:proxy-a"
HOP_2_B = f"{LEAF_2}:proxy_backchannel:proxy-b"


class DualProxyTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock(0.0)
        self.coord = LogoutCoordinator(clock=self.clock)
        participation = LoginParticipation(
            sso_session_id="sso-1",
            user_id="u-1",
            leaves=[
                LeafParticipation(LEAF_1, "hr"),
                LeafParticipation(LEAF_2, "hr"),
            ],
        )
        policies = [
            SystemChannelPolicy(
                "hr",
                [ChannelKind.PROXY_BACKCHANNEL],
                upstream_proxies=("proxy-a", "proxy-b"),
                timeout_seconds=10,
                max_retries=1,
            )
        ]
        self.coord.start(participation, policies)
        self.dispatches = self.coord.dispatch_pending("sso-1")

    def test_four_proxy_hops_dispatched(self):
        self.assertEqual(
            [d.hop_id for d in self.dispatches],
            [HOP_1_A, HOP_1_B, HOP_2_A, HOP_2_B],
        )
        self.assertTrue(all(d.channel is ChannelKind.PROXY_BACKCHANNEL for d in self.dispatches))
        self.assertTrue(
            all(d.requirement is ConfirmationKind.COMPLETE_RECEIPT for d in self.dispatches)
        )

    def test_complete_receipt_from_either_proxy_settles_leaf(self):
        result = self.coord.apply_receipt(
            Receipt(
                "r-l1-a", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=3.0, via_proxy="proxy-a",
            )
        )
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertEqual(result.hop_id, HOP_1_A)
        self.assertTrue(result.leaf_settled)

        leaf = self.coord._campaigns["sso-1"].leaves[LEAF_1]
        self.assertEqual(leaf.settled_via, HOP_1_A)
        self.assertIs(leaf.hops[HOP_1_A].state, HopState.SETTLED)
        # The redundant second-proxy hop is closed as superseded.
        self.assertIs(leaf.hops[HOP_1_B].state, HopState.SUPERSEDED)

        report = self.coord.report("sso-1")
        self.assertEqual(report.settled_leaf_ids, (LEAF_1,))
        waiting_leaves = {w.leaf_session_id for w in report.waiting}
        self.assertEqual(waiting_leaves, {LEAF_2})
        self.assertEqual(len(report.waiting), 2)

        # A later complete receipt arriving via the other proxy for the same
        # leaf is accepted as corroborating evidence, not an error.
        late = self.coord.apply_receipt(
            Receipt(
                "r-l1-b-late", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=4.0, via_proxy="proxy-b",
            )
        )
        self.assertEqual(late.outcome, ReceiptOutcome.ALREADY_SETTLED)
        self.assertIs(leaf.hops[HOP_1_B].state, HopState.SETTLED)

    def test_receipt_for_one_leaf_does_not_testify_for_other(self):
        self.coord.apply_receipt(
            Receipt(
                "r-l1-b", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=2.0, via_proxy="proxy-b",
            )
        )
        report = self.coord.report("sso-1")
        # Only LEAF_1 settled; LEAF_2 still has both proxy hops waiting for
        # complete receipts -- the LEAF_1 event cannot satisfy them.
        self.assertEqual(report.settled_leaf_ids, (LEAF_1,))
        self.assertEqual(
            [(w.hop_id, w.awaiting) for w in report.waiting],
            [
                (HOP_2_A, ConfirmationKind.COMPLETE_RECEIPT),
                (HOP_2_B, ConfirmationKind.COMPLETE_RECEIPT),
            ],
        )

        result_l2 = self.coord.apply_receipt(
            Receipt(
                "r-l2-a", "sso-1", LEAF_2, ReceiptKind.COMPLETE_RECEIPT,
                received_at=5.0, via_proxy="proxy-a",
            )
        )
        self.assertEqual(result_l2.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(self.coord.report("sso-1").is_complete)

    def test_interleaved_receipts_across_leaves_and_proxies(self):
        events = [
            Receipt("e1", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                    1.0, via_proxy="proxy-b"),
            Receipt("e2", "sso-1", LEAF_2, ReceiptKind.DELIVERY_ACK,
                    2.0, via_proxy="proxy-a"),
            Receipt("e3", "sso-1", LEAF_1, ReceiptKind.DELIVERY_ACK,
                    3.0, via_proxy="proxy-a"),
            Receipt("e4", "sso-1", LEAF_2, ReceiptKind.COMPLETE_RECEIPT,
                    4.0, via_proxy="proxy-a"),
        ]
        outcomes = [self.coord.apply_receipt(e).outcome for e in events]
        self.assertEqual(
            [o.value for o in outcomes],
            [
                "accepted_settled",      # LEAF_1 via proxy-b
                "accepted_notified",     # LEAF_2 proxy-a ack only
                "accepted_notified",     # late weak event for settled LEAF_1
                "accepted_settled",      # LEAF_2 via proxy-a complete
            ],
        )
        report = self.coord.report("sso-1")
        self.assertTrue(report.is_complete)
        self.assertEqual(set(report.settled_leaf_ids), {LEAF_1, LEAF_2})

    def test_receipt_from_unconfigured_proxy_rejected(self):
        result = self.coord.apply_receipt(
            Receipt(
                "rogue-proxy", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=2.0, via_proxy="proxy-evil",
            )
        )
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_ROUTE_MISMATCH)
        leaf = self.coord._campaigns["sso-1"].leaves[LEAF_1]
        self.assertIs(leaf.settled_via, None)
        self.assertTrue(all(h.state is HopState.IN_FLIGHT for h in leaf.hops.values()))

    def test_receipt_with_unknown_hop_id_rejected(self):
        result = self.coord.apply_receipt(
            Receipt(
                "bad-hop", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=2.0, hop_id=f"{LEAF_1}:proxy_backchannel:proxy-x",
            )
        )
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_UNKNOWN_HOP)

    def test_receipt_correlated_to_sibling_leaf_hop_id_rejected(self):
        # A hop id that exists but belongs to LEAF_2 is not a valid hop for
        # the LEAF_1 correlation on the same event.
        result = self.coord.apply_receipt(
            Receipt(
                "cross-hop", "sso-1", LEAF_1, ReceiptKind.COMPLETE_RECEIPT,
                received_at=2.0, hop_id=HOP_2_A,
            )
        )
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_UNKNOWN_HOP)


if __name__ == "__main__":
    unittest.main()
