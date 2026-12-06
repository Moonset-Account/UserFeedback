"""Normal happy paths and basic receipt lifecycle."""

import unittest

from federated_logout import (
    CampaignStatus,
    ChannelKind,
    ConfirmationKind,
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


CRM_HOP = "leaf-crm:direct_backchannel"
HR_HOP = "leaf-hr:direct_backchannel"


def make_coordinator(timeout=10.0, max_retries=2, verifier=None):
    clock = ManualClock(0.0)
    coord = LogoutCoordinator(clock=clock, verifier=verifier)
    participation = LoginParticipation(
        sso_session_id="sso-1",
        user_id="u-1",
        opened_at=0.0,
        leaves=[
            LeafParticipation("leaf-crm", "crm"),
            LeafParticipation("leaf-hr", "hr"),
        ],
    )
    policies = [
        SystemChannelPolicy(
            "crm", [ChannelKind.DIRECT_BACKCHANNEL],
            timeout_seconds=timeout, max_retries=max_retries,
        ),
        SystemChannelPolicy(
            "hr", [ChannelKind.DIRECT_BACKCHANNEL],
            timeout_seconds=timeout, max_retries=max_retries,
        ),
    ]
    report = coord.start(participation, policies)
    return clock, coord, report


def complete_receipt(receipt_id, leaf, hop, at, **kwargs):
    return Receipt(
        receipt_id=receipt_id,
        sso_session_id="sso-1",
        leaf_session_id=leaf,
        kind=ReceiptKind.COMPLETE_RECEIPT,
        received_at=at,
        hop_id=hop,
        **kwargs,
    )


class BasicFlowTests(unittest.TestCase):
    def test_initial_report_describes_pending_hops(self):
        _, coord, report = make_coordinator()
        self.assertEqual(report.status, CampaignStatus.IN_PROGRESS)
        self.assertFalse(report.is_complete)
        self.assertEqual(report.total_leaves, 2)
        self.assertEqual(report.total_hops, 2)
        self.assertEqual(len(report.waiting), 2)
        self.assertTrue(all(w.state is HopState.PENDING for w in report.waiting))
        self.assertEqual(
            {w.awaiting for w in report.waiting},
            {ConfirmationKind.COMPLETE_RECEIPT},
        )
        self.assertTrue(all(w.retryable is False for w in report.waiting))

    def test_dispatch_records_attempt_and_deadline(self):
        clock, coord, _ = make_coordinator(timeout=10)
        dispatches = coord.dispatch_pending("sso-1")
        self.assertEqual([d.hop_id for d in dispatches], [CRM_HOP, HR_HOP])
        first = dispatches[0]
        self.assertEqual(first.attempt, 1)
        self.assertEqual(first.issued_at, 0.0)
        self.assertEqual(first.deadline_at, 10.0)
        self.assertEqual(first.dispatch_id, f"sso-1::{CRM_HOP}::a1")
        self.assertEqual(first.notification_ref, f"logout-notification:sso-1::{CRM_HOP}::a1")
        self.assertIs(first.requirement, ConfirmationKind.COMPLETE_RECEIPT)
        # Pending dispatch is one-shot: a second call has nothing to issue.
        self.assertEqual(coord.dispatch_pending("sso-1"), [])
        # Report now reflects in-flight attempts with deadlines.
        item = next(w for w in coord.report("sso-1").waiting if w.hop_id == CRM_HOP)
        self.assertIs(item.state, HopState.IN_FLIGHT)
        self.assertEqual(item.attempt, 1)
        self.assertEqual(item.deadline_at, 10.0)

    def test_complete_receipts_settle_each_leaf_and_campaign(self):
        clock, coord, _ = make_coordinator()
        coord.dispatch_pending("sso-1")

        res_crm = coord.apply_receipt(
            complete_receipt("r-crm", "leaf-crm", CRM_HOP, 1.0,
                             proof={"session_terminated": True})
        )
        self.assertEqual(res_crm.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(res_crm.leaf_settled)
        self.assertFalse(res_crm.campaign_complete)
        self.assertIsNone(res_crm.awaiting)

        res_hr = coord.apply_receipt(
            complete_receipt("r-hr", "leaf-hr", HR_HOP, 2.0)
        )
        self.assertEqual(res_hr.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(res_hr.campaign_complete)

        report = coord.report("sso-1")
        self.assertTrue(report.is_complete)
        self.assertEqual(report.status, CampaignStatus.COMPLETE)
        self.assertEqual(report.settled_leaf_ids, ("leaf-crm", "leaf-hr"))
        self.assertEqual(set(report.settled_hop_ids), {CRM_HOP, HR_HOP})
        self.assertEqual(report.waiting, ())

    def test_duplicate_receipt_id_is_idempotent(self):
        _, coord, _ = make_coordinator()
        coord.dispatch_pending("sso-1")
        receipt = complete_receipt("dup-1", "leaf-crm", CRM_HOP, 1.0)

        first = coord.apply_receipt(receipt)
        second = coord.apply_receipt(receipt)
        self.assertEqual(first.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertEqual(second.outcome, ReceiptOutcome.DUPLICATE)
        # The duplicate must not change settlement of the other leaf.
        waiting = coord.waiting("sso-1")
        self.assertEqual([w.leaf_session_id for w in waiting], ["leaf-hr"])
        self.assertEqual(waiting[0].state, HopState.IN_FLIGHT)

    def test_invalid_validity_flag_rejected_without_state_change(self):
        _, coord, _ = make_coordinator()
        coord.dispatch_pending("sso-1")
        bad = complete_receipt("bad-valid", "leaf-crm", CRM_HOP, 1.0, valid=False)
        result = coord.apply_receipt(bad)
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_INVALID)
        item = next(w for w in coord.waiting("sso-1") if w.hop_id == CRM_HOP)
        self.assertIs(item.state, HopState.IN_FLIGHT)
        self.assertIsNone(item.last_receipt_id)

    def test_incomplete_settlement_receipt_rejected(self):
        _, coord, _ = make_coordinator()
        coord.dispatch_pending("sso-1")
        bad = complete_receipt("bad-complete", "leaf-crm", CRM_HOP, 1.0, complete=False)
        result = coord.apply_receipt(bad)
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_INCOMPLETE)
        item = next(w for w in coord.waiting("sso-1") if w.hop_id == CRM_HOP)
        self.assertIs(item.state, HopState.IN_FLIGHT)

    def test_injected_verifier_can_reject_receipt(self):
        _, coord, _ = make_coordinator(verifier=lambda receipt: False)
        coord.dispatch_pending("sso-1")
        result = coord.apply_receipt(complete_receipt("v1", "leaf-crm", CRM_HOP, 1.0))
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_INVALID)

    def test_verifier_exception_is_contained_as_rejection(self):
        def boom(receipt):
            raise RuntimeError("simulated verification backend failure")

        _, coord, _ = make_coordinator(verifier=boom)
        coord.dispatch_pending("sso-1")
        result = coord.apply_receipt(complete_receipt("v2", "leaf-crm", CRM_HOP, 1.0))
        self.assertEqual(result.outcome, ReceiptOutcome.REJECTED_INVALID)

    def test_failure_receipt_marks_hop_failed_and_retryable(self):
        _, coord, _ = make_coordinator(max_retries=2)
        coord.dispatch_pending("sso-1")
        failure = Receipt(
            receipt_id="f1",
            sso_session_id="sso-1",
            leaf_session_id="leaf-crm",
            kind=ReceiptKind.LOGOUT_FAILURE,
            received_at=3.0,
            hop_id=CRM_HOP,
            detail="system rejected logout request",
        )
        result = coord.apply_receipt(failure)
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_FAILURE)
        item = next(w for w in coord.waiting("sso-1") if w.hop_id == CRM_HOP)
        self.assertIs(item.state, HopState.FAILED)
        self.assertTrue(item.retryable)
        self.assertFalse(item.retries_exhausted)
        self.assertEqual(item.detail, "system rejected logout request")

    def test_receipt_kind_accepts_string_token(self):
        # Synthetic events may arrive as plain dicts/strings in some adapters;
        # the public Receipt keeps enum fields but the coordinator normalises.
        _, coord, _ = make_coordinator()
        coord.dispatch_pending("sso-1")
        receipt = Receipt(
            receipt_id="str-kind",
            sso_session_id="sso-1",
            leaf_session_id="leaf-crm",
            kind="complete_receipt",  # type: ignore[arg-type]
            received_at=1.0,
            hop_id=CRM_HOP,
        )
        result = coord.apply_receipt(receipt)
        self.assertEqual(result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)


if __name__ == "__main__":
    unittest.main()
