"""End-to-end synthetic narrative covering every clause of the task.

Timeline (all data is local and synthetic; no network I/O):

* User u-7 has SSO login ``sso-u7-01`` opening CRM (direct back-channel),
  HR behind two independent upstream proxies, and Wiki requiring browser
  foreground confirmation.
* A second login of the same user (``sso-u7-02``) opens another CRM
  session later; a mis-correlated receipt tries to end it with the first
  login's leaf id and must be rejected.
* Events interleave: complete receipts, a background sign-off on the
  foreground branch, dual-proxy redundancy, a duplicate delivery, a
  partial timeout with retry, and finally the foreground confirmation.
"""

import unittest

from federated_logout import (
    ChannelKind,
    ConfirmationKind,
    HopState,
    LoginParticipation,
    LeafParticipation,
    LogoutCoordinator,
    ManualClock,
    Receipt,
    ReceiptKind,
    ReceiptOutcome,
    SystemChannelPolicy,
)

SSO_1 = "sso-u7-01"
SSO_2 = "sso-u7-02"
USER = "u-7"

CRM_1 = "sess-crm-0001"
HR_1 = "sess-hr-0001"
WIKI_1 = "sess-wiki-0001"
CRM_2 = "sess-crm-0002"

CRM_HOP_1 = f"{CRM_1}:direct_backchannel"
CRM_HOP_2 = f"{CRM_2}:direct_backchannel"
HR_EAST = f"{HR_1}:proxy_backchannel:proxy-hr-east"
HR_WEST = f"{HR_1}:proxy_backchannel:proxy-hr-west"
WIKI_FRONT = f"{WIKI_1}:frontchannel_browser"


class FullNarrativeTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock(0.0)
        self.coord = LogoutCoordinator(clock=self.clock)

        login_1 = LoginParticipation(
            sso_session_id=SSO_1,
            user_id=USER,
            opened_at=0.0,
            leaves=[
                LeafParticipation(CRM_1, "crm"),
                LeafParticipation(HR_1, "hr"),
                LeafParticipation(WIKI_1, "wiki"),
            ],
        )
        login_2 = LoginParticipation(
            sso_session_id=SSO_2,
            user_id=USER,
            opened_at=50.0,
            leaves=[LeafParticipation(CRM_2, "crm")],
        )
        policies = [
            SystemChannelPolicy(
                "crm", [ChannelKind.DIRECT_BACKCHANNEL], timeout_seconds=30
            ),
            SystemChannelPolicy(
                "hr",
                [ChannelKind.PROXY_BACKCHANNEL],
                upstream_proxies=("proxy-hr-east", "proxy-hr-west"),
                timeout_seconds=10,
                max_retries=2,
            ),
            SystemChannelPolicy(
                "wiki", [ChannelKind.FRONTCHANNEL_BROWSER],
                timeout_seconds=10,
                max_retries=2,
            ),
        ]
        self.coord.start(login_1, policies)
        self.coord.start(login_2, policies)

    def receipt(self, rid, sso, leaf, kind, at, **kw):
        return Receipt(
            receipt_id=rid, sso_session_id=sso, leaf_session_id=leaf,
            kind=kind, received_at=at, user_id=USER, **kw
        )

    def test_full_interleaved_logout_narrative(self):
        # t=0: dispatch campaign 1's four hops.
        d1 = self.coord.dispatch_pending(SSO_1)
        self.assertEqual(
            sorted(d.hop_id for d in d1),
            sorted([CRM_HOP_1, HR_EAST, HR_WEST, WIKI_FRONT]),
        )
        # Campaign 2 is registered but not dispatched yet: its hop is
        # PENDING and already appears in the waiting report.
        waiting_2 = self.coord.waiting(SSO_2)
        self.assertEqual(len(waiting_2), 1)
        self.assertEqual(waiting_2[0].hop_id, CRM_HOP_2)
        self.assertIs(waiting_2[0].state, HopState.PENDING)
        self.assertEqual(waiting_2[0].attempt, 0)

        # t=2: CRM direct complete receipt settles the CRM leaf.
        self.clock.set(2.0)
        r = self.coord.apply_receipt(
            self.receipt("crm-ok-1", SSO_1, CRM_1, ReceiptKind.COMPLETE_RECEIPT,
                         2.0, hop_id=CRM_HOP_1,
                         proof={"session_terminated": True})
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_SETTLED)

        # t=3: Wiki's front branch receives only a background sign-off.
        self.clock.set(3.0)
        r = self.coord.apply_receipt(
            self.receipt("wiki-bg-ack", SSO_1, WIKI_1, ReceiptKind.DELIVERY_ACK,
                         3.0, hop_id=WIKI_FRONT,
                         detail="wiki backend acknowledged front-channel push")
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_NOTIFIED)
        wiki_item = next(w for w in self.coord.waiting(SSO_1) if w.hop_id == WIKI_FRONT)
        self.assertIs(wiki_item.state, HopState.NOTIFIED)
        self.assertEqual(wiki_item.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)

        # t=4: HR leaf's complete receipt arrives via the EAST proxy.
        self.clock.set(4.0)
        r = self.coord.apply_receipt(
            self.receipt("hr-east-ok", SSO_1, HR_1, ReceiptKind.COMPLETE_RECEIPT,
                         4.0, via_proxy="proxy-hr-east")
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertEqual(r.hop_id, HR_EAST)
        hr_leaf = self.coord._campaigns[SSO_1].leaves[HR_1]
        self.assertEqual(hr_leaf.settled_via, HR_EAST)
        self.assertIs(hr_leaf.hops[HR_WEST].state, HopState.SUPERSEDED)

        # t=6: duplicate delivery of the CRM receipt is idempotent.
        self.clock.set(6.0)
        dup = self.receipt("crm-ok-1", SSO_1, CRM_1, ReceiptKind.COMPLETE_RECEIPT,
                           2.0, hop_id=CRM_HOP_1)
        self.assertEqual(
            self.coord.apply_receipt(dup).outcome, ReceiptOutcome.DUPLICATE
        )

        # t=8: a receipt for the same user's SECOND login but carrying the
        # FIRST login's leaf id is a cross-session mix-up: rejected, and
        # SSO-2 stays untouched.
        self.clock.set(8.0)
        cross = self.receipt(
            "cross-mix-1", SSO_2, CRM_1, ReceiptKind.COMPLETE_RECEIPT,
            8.0, hop_id=CRM_HOP_1,
        )
        self.assertEqual(
            self.coord.apply_receipt(cross).outcome,
            ReceiptOutcome.REJECTED_UNKNOWN_LEAF,
        )
        self.assertIs(self.coord.waiting(SSO_2)[0].state, HopState.PENDING)

        # t=10: HR/Wiki attempt deadlines (10s from t=0) expire.  Among
        # SSO-1's hops only Wiki is still open (CRM settled, HR east
        # settled, HR west superseded).
        self.clock.set(10.0)
        timeout = self.coord.advance(SSO_1)
        self.assertEqual([w.hop_id for w in timeout.newly_timed_out], [WIKI_FRONT])
        mid_waiting = {w.hop_id: w for w in timeout.report.waiting}
        self.assertEqual(set(mid_waiting), {WIKI_FRONT})
        self.assertEqual(
            mid_waiting[WIKI_FRONT].awaiting,
            ConfirmationKind.FOREGROUND_CONFIRMATION,
        )
        self.assertTrue(mid_waiting[WIKI_FRONT].notification_delivered)
        self.assertIs(
            mid_waiting[WIKI_FRONT].last_receipt_kind,
            ReceiptKind.DELIVERY_ACK,
        )

        # Partial timeout -> retry the missing Wiki hop (attempt 2).
        retry = self.coord.retry_missing(SSO_1)
        self.assertEqual([d.hop_id for d in retry.dispatches], [WIKI_FRONT])
        self.assertEqual(retry.dispatches[0].attempt, 2)
        self.assertEqual(retry.dispatches[0].issued_at, 10.0)
        self.assertEqual(retry.dispatches[0].deadline_at, 20.0)

        # t=12: a second background sign-off on the retried front attempt
        # still only proves delivery.
        self.clock.set(12.0)
        r = self.coord.apply_receipt(
            self.receipt("wiki-bg-ack-2", SSO_1, WIKI_1, ReceiptKind.DELIVERY_ACK,
                         12.0, hop_id=WIKI_FRONT)
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_NOTIFIED)

        # t=15: the browser foreground confirmation finally arrives.
        self.clock.set(15.0)
        r = self.coord.apply_receipt(
            self.receipt("wiki-fg-ok", SSO_1, WIKI_1,
                         ReceiptKind.FOREGROUND_CONFIRM, 15.0, hop_id=WIKI_FRONT,
                         proof={"browser_foreground": True})
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        report_1 = self.coord.report(SSO_1)
        self.assertTrue(report_1.is_complete)
        self.assertEqual(
            set(report_1.settled_leaf_ids), {CRM_1, HR_1, WIKI_1}
        )
        self.assertEqual(report_1.waiting, ())

        # t=16: the west proxy's redundant complete receipt arrives after
        # the east path already settled HR: accepted as corroboration.
        self.clock.set(16.0)
        r = self.coord.apply_receipt(
            self.receipt("hr-west-ok-late", SSO_1, HR_1,
                         ReceiptKind.COMPLETE_RECEIPT, 16.0,
                         via_proxy="proxy-hr-west")
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ALREADY_SETTLED)

        # t=20: the second login dispatches its own CRM session.
        self.clock.set(20.0)
        d2 = self.coord.dispatch_pending(SSO_2)
        self.assertEqual([d.hop_id for d in d2], [CRM_HOP_2])
        self.assertEqual(d2[0].deadline_at, 50.0)  # 20 + 30s policy timeout

        # t=21: the correct receipt for the second login's own CRM leaf
        # settles exactly that session.
        self.clock.set(21.0)
        r = self.coord.apply_receipt(
            self.receipt("crm-ok-2", SSO_2, CRM_2, ReceiptKind.COMPLETE_RECEIPT,
                         21.0, hop_id=CRM_HOP_2)
        )
        self.assertEqual(r.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(r.campaign_complete)
        self.assertTrue(self.coord.report(SSO_2).is_complete)

        # Final isolation assertion: the two campaigns hold disjoint leaves.
        self.assertEqual(
            self.coord.report(SSO_1).settled_leaf_ids, (CRM_1, HR_1, WIKI_1)
        )
        self.assertEqual(
            self.coord.report(SSO_2).settled_leaf_ids, (CRM_2,)
        )

    def test_waiting_report_shape_after_partial_events(self):
        # Focused check of the exact WaitingItem contract that answers
        # "which hop awaits which confirmation".
        self.coord.dispatch_pending(SSO_1)
        self.coord.apply_receipt(
            self.receipt("crm-ok", SSO_1, CRM_1, ReceiptKind.COMPLETE_RECEIPT,
                         1.0, hop_id=CRM_HOP_1)
        )
        items = {w.hop_id: w for w in self.coord.waiting(SSO_1)}
        # CRM gone; HR has two proxy hops awaiting complete receipts;
        # Wiki has one front hop awaiting foreground confirmation.
        self.assertNotIn(CRM_HOP_1, items)
        self.assertEqual(items[HR_EAST].awaiting, ConfirmationKind.COMPLETE_RECEIPT)
        self.assertEqual(items[HR_WEST].awaiting, ConfirmationKind.COMPLETE_RECEIPT)
        self.assertEqual(
            items[WIKI_FRONT].awaiting,
            ConfirmationKind.FOREGROUND_CONFIRMATION,
        )
        for item in items.values():
            self.assertEqual(item.attempt, 1)
            self.assertEqual(item.max_attempts, 3)
            self.assertFalse(item.retries_exhausted)


if __name__ == "__main__":
    unittest.main()
