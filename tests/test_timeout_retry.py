"""Partial timeout, retry of missing hops, and the waiting confirmation report."""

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

OK_HOP = "leaf-ok:direct_backchannel"
TP_HOP = "leaf-timeout-proxy:proxy_backchannel:proxy-tp"
FG_HOP = "leaf-timeout-front:frontchannel_browser"


def build_partial_timeout_coordinator(max_retries=1):
    clock = ManualClock(0.0)
    coord = LogoutCoordinator(clock=clock)
    participation = LoginParticipation(
        sso_session_id="sso-1",
        user_id="u-1",
        leaves=[
            LeafParticipation("leaf-ok", "ok"),
            LeafParticipation("leaf-timeout-proxy", "tp"),
            LeafParticipation("leaf-timeout-front", "tf"),
        ],
    )
    policies = [
        SystemChannelPolicy("ok", [ChannelKind.DIRECT_BACKCHANNEL], timeout_seconds=10),
        SystemChannelPolicy(
            "tp", [ChannelKind.PROXY_BACKCHANNEL],
            upstream_proxies=("proxy-tp",), timeout_seconds=10, max_retries=max_retries,
        ),
        SystemChannelPolicy(
            "tf", [ChannelKind.FRONTCHANNEL_BROWSER],
            timeout_seconds=10, max_retries=max_retries,
        ),
    ]
    coord.start(participation, policies)
    coord.dispatch_pending("sso-1")
    return clock, coord


class TimeoutRetryTests(unittest.TestCase):
    def test_no_timeout_before_deadline(self):
        clock, coord = build_partial_timeout_coordinator()
        clock.set(9.0)
        report = coord.advance("sso-1")
        self.assertEqual(report.newly_timed_out, ())
        self.assertEqual(len(coord.waiting("sso-1")), 3)

    def test_partial_timeout_names_exact_hops_and_confirmation_kinds(self):
        clock, coord = build_partial_timeout_coordinator()

        # One leaf settles early.
        clock.set(5.0)
        settled = coord.apply_receipt(
            Receipt("r-ok", "sso-1", "leaf-ok", ReceiptKind.COMPLETE_RECEIPT,
                    5.0, hop_id=OK_HOP)
        )
        self.assertEqual(settled.outcome, ReceiptOutcome.ACCEPTED_SETTLED)

        # At t=10 the two remaining hops hit their deadline.
        clock.set(10.0)
        timeout = coord.advance("sso-1")
        timed_ids = sorted(w.hop_id for w in timeout.newly_timed_out)
        self.assertEqual(timed_ids, sorted([TP_HOP, FG_HOP]))

        waiting = {w.hop_id: w for w in timeout.report.waiting}
        self.assertEqual(set(waiting), {TP_HOP, FG_HOP})

        proxy_item = waiting[TP_HOP]
        self.assertIs(proxy_item.channel, ChannelKind.PROXY_BACKCHANNEL)
        self.assertEqual(proxy_item.via_proxy, "proxy-tp")
        self.assertEqual(proxy_item.awaiting, ConfirmationKind.COMPLETE_RECEIPT)
        self.assertIs(proxy_item.state, HopState.TIMED_OUT)
        self.assertTrue(proxy_item.retryable)
        self.assertEqual(proxy_item.attempt, 1)
        self.assertEqual(proxy_item.max_attempts, 2)
        self.assertEqual(proxy_item.deadline_at, 10.0)

        front_item = waiting[FG_HOP]
        self.assertIs(front_item.channel, ChannelKind.FRONTCHANNEL_BROWSER)
        self.assertIsNone(front_item.via_proxy)
        self.assertEqual(front_item.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)
        self.assertIs(front_item.state, HopState.TIMED_OUT)

    def test_retry_opens_second_attempts_for_missing_only(self):
        clock, coord = build_partial_timeout_coordinator()
        clock.set(5.0)
        coord.apply_receipt(
            Receipt("r-ok", "sso-1", "leaf-ok", ReceiptKind.COMPLETE_RECEIPT,
                    5.0, hop_id=OK_HOP)
        )
        clock.set(10.0)
        coord.advance("sso-1")

        retry = coord.retry_missing("sso-1")
        self.assertEqual(sorted(retry.retried_hop_ids), sorted([TP_HOP, FG_HOP]))
        self.assertEqual(retry.exhausted, ())
        self.assertEqual(len(retry.dispatches), 2)
        for dispatch in retry.dispatches:
            self.assertEqual(dispatch.attempt, 2)
            self.assertEqual(dispatch.issued_at, 10.0)
            self.assertEqual(dispatch.deadline_at, 20.0)
            self.assertIn("::a2", dispatch.dispatch_id)

        # The settled hop was not retried.
        self.assertNotIn(OK_HOP, retry.retried_hop_ids)
        # New attempts are in flight again.
        states = {w.hop_id: w.state for w in coord.waiting("sso-1")}
        self.assertIs(states[TP_HOP], HopState.IN_FLIGHT)
        self.assertIs(states[FG_HOP], HopState.IN_FLIGHT)

    def test_retry_then_receipt_completes(self):
        clock, coord = build_partial_timeout_coordinator()
        clock.set(10.0)
        coord.advance("sso-1")
        retry = coord.retry_missing("sso-1")  # all three get attempt 2
        self.assertEqual(len(retry.dispatches), 3)

        clock.set(15.0)
        ok_result = coord.apply_receipt(
            Receipt("r-ok-2", "sso-1", "leaf-ok", ReceiptKind.COMPLETE_RECEIPT,
                    15.0, hop_id=OK_HOP)
        )
        self.assertEqual(ok_result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        proxy_result = coord.apply_receipt(
            Receipt("r-tp-2", "sso-1", "leaf-timeout-proxy",
                    ReceiptKind.COMPLETE_RECEIPT, 15.0, via_proxy="proxy-tp")
        )
        self.assertEqual(proxy_result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)

        clock.set(16.0)
        # Foreground confirmation arrives on the retried front hop.
        fg_result = coord.apply_receipt(
            Receipt("r-fg-2", "sso-1", "leaf-timeout-front",
                    ReceiptKind.FOREGROUND_CONFIRM, 16.0, hop_id=FG_HOP)
        )
        self.assertEqual(fg_result.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(coord.report("sso-1").is_complete)

    def test_retries_exhausted_reported_then_late_receipt_still_settles(self):
        clock, coord = build_partial_timeout_coordinator(max_retries=1)
        # First timeout at 10 -> retry gives attempt 2 (last).
        clock.set(10.0)
        coord.advance("sso-1")
        retry1 = coord.retry_missing("sso-1")
        self.assertEqual(len(retry1.dispatches), 3)  # all three hops retry
        # Settle the early one again? It was settled at... no, in this test
        # nobody settled leaf-ok yet. Settle ok now, and proxy too.
        clock.set(11.0)
        coord.apply_receipt(
            Receipt("r-ok", "sso-1", "leaf-ok", ReceiptKind.COMPLETE_RECEIPT,
                    11.0, hop_id=OK_HOP)
        )
        coord.apply_receipt(
            Receipt("r-tp", "sso-1", "leaf-timeout-proxy",
                    ReceiptKind.COMPLETE_RECEIPT, 11.0, via_proxy="proxy-tp")
        )
        # Second deadline for the front hop expires at 20.
        clock.set(20.0)
        second_timeout = coord.advance("sso-1")
        self.assertEqual([w.hop_id for w in second_timeout.newly_timed_out], [FG_HOP])

        retry2 = coord.retry_missing("sso-1")
        self.assertEqual(retry2.dispatches, ())
        self.assertEqual([w.hop_id for w in retry2.exhausted], [FG_HOP])

        item = coord.waiting("sso-1")[0]
        self.assertEqual(item.hop_id, FG_HOP)
        self.assertIs(item.state, HopState.EXHAUSTED)
        self.assertEqual(item.attempt, 2)
        self.assertEqual(item.max_attempts, 2)
        self.assertFalse(item.retryable)
        self.assertTrue(item.retries_exhausted)
        self.assertEqual(item.awaiting, ConfirmationKind.FOREGROUND_CONFIRMATION)

        # A valid late foreground confirmation still settles the actual
        # session -- exhaustion stops retries, not evidence acceptance.
        clock.set(25.0)
        late = coord.apply_receipt(
            Receipt("r-fg-late", "sso-1", "leaf-timeout-front",
                    ReceiptKind.FOREGROUND_CONFIRM, 25.0, hop_id=FG_HOP)
        )
        self.assertEqual(late.outcome, ReceiptOutcome.ACCEPTED_SETTLED)
        self.assertTrue(coord.report("sso-1").is_complete)

    def test_background_ack_does_not_extend_deadline(self):
        clock = ManualClock(0.0)
        coord = LogoutCoordinator(clock=clock)
        coord.start(
            LoginParticipation(
                "sso-1", "u-1", [LeafParticipation("leaf-fg", "tf")]
            ),
            [SystemChannelPolicy(
                "tf", [ChannelKind.FRONTCHANNEL_BROWSER],
                timeout_seconds=5, max_retries=2,
            )],
        )
        coord.dispatch_pending("sso-1")
        clock.set(2.0)
        coord.apply_receipt(
            Receipt("ack", "sso-1", "leaf-fg", ReceiptKind.DELIVERY_ACK,
                    2.0, hop_id="leaf-fg:frontchannel_browser")
        )
        item = coord.waiting("sso-1")[0]
        self.assertIs(item.state, HopState.NOTIFIED)
        self.assertEqual(item.deadline_at, 5.0)

        clock.set(5.0)
        timeout = coord.advance("sso-1")
        self.assertEqual(len(timeout.newly_timed_out), 1)
        timed_item = timeout.newly_timed_out[0]
        self.assertIs(timed_item.state, HopState.TIMED_OUT)
        self.assertTrue(timed_item.notification_delivered)
        self.assertIs(timed_item.last_receipt_kind, ReceiptKind.DELIVERY_ACK)
        # Retry issues a fresh attempt with a fresh deadline.
        retry = coord.retry_missing("sso-1")
        self.assertEqual(retry.dispatches[0].attempt, 2)
        self.assertEqual(retry.dispatches[0].deadline_at, 10.0)

    def test_retry_of_failed_hop(self):
        clock = ManualClock(0.0)
        coord = LogoutCoordinator(clock=clock)
        coord.start(
            LoginParticipation(
                "sso-1", "u-1", [LeafParticipation("leaf-x", "crm")]
            ),
            [SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL],
                                 timeout_seconds=10, max_retries=1)],
        )
        coord.dispatch_pending("sso-1")
        coord.apply_receipt(
            Receipt("f1", "sso-1", "leaf-x", ReceiptKind.LOGOUT_FAILURE,
                    1.0, hop_id="leaf-x:direct_backchannel", detail="500")
        )
        retry = coord.retry_missing("sso-1")
        self.assertEqual(len(retry.dispatches), 1)
        self.assertEqual(retry.dispatches[0].attempt, 2)
        coord.apply_receipt(
            Receipt("ok2", "sso-1", "leaf-x", ReceiptKind.COMPLETE_RECEIPT,
                    3.0, hop_id="leaf-x:direct_backchannel")
        )
        self.assertTrue(coord.report("sso-1").is_complete)


if __name__ == "__main__":
    unittest.main()
