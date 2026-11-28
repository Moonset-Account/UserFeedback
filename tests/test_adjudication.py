import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication import (
    BLOCKED,
    FINALIZABLE,
    REVOKED,
    FreezeReceiptRecorded,
    RecoveryRequested,
    RecoveryRevoked,
    adjudicate,
)
from recovery_adjudication.adjudicator import (
    REASON_NO_COMMON_WINDOW,
    REASON_NOT_BY_AS_OF,
    REASON_UNCOVERED_IDENTITY,
)


def _happy_events():
    req = RecoveryRequested(
        order_id="o1",
        account_id="acct",
        request_domain="svc.example",
        identities=("i1", "i2"),
        ts=10,
        seq=0,
    )
    r1 = FreezeReceiptRecorded(
        order_id="o1", identity_id="i1", issuer_domain="svc.example",
        start_ts=11, end_ts=20, ts=12, seq=1,
    )
    r2 = FreezeReceiptRecorded(
        order_id="o1", identity_id="i2", issuer_domain="svc.example",
        start_ts=12, end_ts=18, ts=13, seq=2,
    )
    return [req, r1, r2]


class AdjudicationTests(unittest.TestCase):
    def test_happy_path_earliest_instant(self):
        result = adjudicate(_happy_events(), revocable_period=3, as_of=30)
        decision = result.decisions[0]
        self.assertEqual(decision.status, FINALIZABLE)
        # not_before = 10 + 3 = 13; common window = [12, 18); earliest = 13.
        self.assertEqual(decision.not_before_ts, 13)
        self.assertEqual(decision.earliest_finalizable_ts, 13)
        self.assertEqual(decision.common_windows, ((12, 18),))
        self.assertEqual(result.anomalies, ())

    def test_earliest_waits_for_coverage_when_window_starts_later(self):
        events = _happy_events()
        # Revocable window ends after coverage starts: not_before = 14.
        result = adjudicate(events, revocable_period=4, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, FINALIZABLE)
        self.assertEqual(d.earliest_finalizable_ts, 14)

    def test_blocked_when_revocable_window_outlives_coverage(self):
        result = adjudicate(_happy_events(), revocable_period=10, as_of=30)
        # not_before = 20, common window [12, 18) already closed.
        d = result.decisions[0]
        self.assertEqual(d.status, BLOCKED)
        self.assertEqual(d.blocked_reason, REASON_NOT_BY_AS_OF)

    def test_domain_mismatch_receipt_is_rejected(self):
        events = _happy_events()
        events[1] = FreezeReceiptRecorded(
            order_id="o1", identity_id="i1", issuer_domain="evil.example",
            start_ts=11, end_ts=20, ts=12, seq=1,
        )
        result = adjudicate(events, revocable_period=1, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, BLOCKED)
        self.assertEqual(d.blocked_reason, REASON_UNCOVERED_IDENTITY)
        self.assertTrue(any(a.code == "domain_mismatch" for a in result.anomalies))

    def test_stale_revocation_cannot_touch_later_order(self):
        events = _happy_events() + [
            # Revocation at t=9 predates the order opened at t=10.
            RecoveryRevoked(order_id="o1", ts=9, seq=9),
        ]
        result = adjudicate(events, revocable_period=5, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, FINALIZABLE)
        self.assertTrue(any(a.code == "stale_revocation" for a in result.anomalies))

    def test_in_window_revocation_revokes(self):
        events = _happy_events() + [
            # Window [10, 15); revocation at 14 is inside.
            RecoveryRevoked(order_id="o1", ts=14, seq=9),
        ]
        result = adjudicate(events, revocable_period=5, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, REVOKED)
        self.assertIsNone(d.earliest_finalizable_ts)

    def test_revocation_on_window_end_is_expired_half_open(self):
        events = _happy_events() + [
            # Window [10, 15); t=15 is outside (half-open).
            RecoveryRevoked(order_id="o1", ts=15, seq=9),
        ]
        result = adjudicate(events, revocable_period=5, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, FINALIZABLE)
        self.assertTrue(any(a.code == "expired_revocation" for a in result.anomalies))

    def test_revocation_at_window_start_is_inside(self):
        events = _happy_events() + [
            RecoveryRevoked(order_id="o1", ts=10, seq=9),
        ]
        result = adjudicate(events, revocable_period=5, as_of=30)
        self.assertEqual(result.decisions[0].status, REVOKED)

    def test_missing_receipt_for_one_identity_blocks(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1", "i2"), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=11, end_ts=20, ts=12, seq=1,
            ),
        ]
        result = adjudicate(events, revocable_period=1, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, BLOCKED)
        self.assertEqual(d.blocked_reason, REASON_UNCOVERED_IDENTITY)

    def test_no_common_freeze_window_blocks(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1", "i2"), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=11, end_ts=15, ts=12, seq=1,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i2", issuer_domain="d",
                start_ts=15, end_ts=19, ts=12, seq=2,
            ),
        ]
        result = adjudicate(events, revocable_period=1, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, BLOCKED)
        self.assertEqual(d.blocked_reason, REASON_NO_COMMON_WINDOW)

    def test_gap_then_second_common_segment_still_finalizes(self):
        # i1 covers [11,15) and [17,20); i2 covers [12,20).
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1", "i2"), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=11, end_ts=15, ts=12, seq=1,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=17, end_ts=20, ts=12, seq=2,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i2", issuer_domain="d",
                start_ts=12, end_ts=20, ts=12, seq=3,
            ),
        ]
        # not_before = 16 falls in the gap; earliest covered instant = 17.
        result = adjudicate(events, revocable_period=6, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, FINALIZABLE)
        self.assertEqual(d.earliest_finalizable_ts, 17)
        self.assertEqual(d.common_windows, ((12, 15), (17, 20)))

    def test_antedated_and_malformed_receipts_are_anomalies(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1",), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=8, end_ts=20, ts=9, seq=1,
            ),
        ]
        result = adjudicate(events, revocable_period=1, as_of=30)
        self.assertEqual(result.decisions[0].blocked_reason,
                         REASON_UNCOVERED_IDENTITY)
        self.assertTrue(
            any(a.code == "antedated_receipt" for a in result.anomalies)
        )

        events[1] = FreezeReceiptRecorded(
            order_id="o1", identity_id="i1", issuer_domain="d",
            start_ts=20, end_ts=20, ts=12, seq=1,
        )
        result = adjudicate(events, revocable_period=1, as_of=30)
        self.assertTrue(
            any(a.code == "malformed_receipt_interval" for a in result.anomalies)
        )

    def test_as_of_clamps_finalization(self):
        result = adjudicate(_happy_events(), revocable_period=3, as_of=12)
        # Earliest instant 13 is beyond the horizon 12.
        d = result.decisions[0]
        self.assertEqual(d.status, BLOCKED)
        self.assertEqual(d.blocked_reason, REASON_NOT_BY_AS_OF)

    def test_per_order_revocable_period_override(self):
        req = RecoveryRequested(
            order_id="o1", account_id="a", request_domain="d",
            identities=("i1",), ts=10, seq=0, revocable_period=8,
        )
        rcpt = FreezeReceiptRecorded(
            order_id="o1", identity_id="i1", issuer_domain="d",
            start_ts=11, end_ts=30, ts=12, seq=1,
        )
        result = adjudicate([req, rcpt], revocable_period=1, as_of=30)
        d = result.decisions[0]
        self.assertEqual(d.status, FINALIZABLE)
        self.assertEqual(d.earliest_finalizable_ts, 18)

    def test_unknown_order_references_are_anomalies_not_errors(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1",), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="ghost", identity_id="i1", issuer_domain="d",
                start_ts=11, end_ts=20, ts=12, seq=1,
            ),
            RecoveryRevoked(order_id="ghost", ts=13, seq=2),
        ]
        result = adjudicate(events, revocable_period=2, as_of=30)
        codes = {a.code for a in result.anomalies}
        self.assertIn("receipt_unknown_order", codes)
        self.assertIn("revocation_unknown_order", codes)

    def test_empty_log_raises(self):
        with self.assertRaises(ValueError):
            adjudicate([], revocable_period=1)


if __name__ == "__main__":
    unittest.main()
