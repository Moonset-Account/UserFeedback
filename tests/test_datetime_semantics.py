import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication import (  # noqa: E402
    FreezeReceiptRecorded,
    RecoveryRequested,
    RecoveryRevoked,
    adjudicate,
)


class DatetimeSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.t0 = datetime(2026, 11, 29, 10, 0, 0)
        self.events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1", "i2"), ts=self.t0, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=self.t0 + timedelta(minutes=1),
                end_ts=self.t0 + timedelta(minutes=30),
                ts=self.t0, seq=1,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i2", issuer_domain="d",
                start_ts=self.t0 + timedelta(minutes=5),
                end_ts=self.t0 + timedelta(minutes=20),
                ts=self.t0, seq=2,
            ),
        ]

    def test_revocation_window_with_timedelta(self):
        events = self.events + [
            RecoveryRevoked(
                order_id="o1",
                ts=self.t0 + timedelta(minutes=10),
                seq=3,
            ),
        ]
        result = adjudicate(events, revocable_period=timedelta(minutes=15))
        self.assertEqual(result.decisions[0].status, "revoked")

    def test_earliest_instant_with_datetime_and_default_horizon(self):
        # Receipts are recorded at t0 but describe windows ending later; the
        # default as_of must extend to those window ends, not stop at t0.
        result = adjudicate(
            self.events, revocable_period=timedelta(minutes=15)
        )
        decision = result.decisions[0]
        self.assertEqual(decision.status, "finalizable")
        self.assertEqual(
            decision.earliest_finalizable_ts,
            self.t0 + timedelta(minutes=15),
        )

    def test_negative_numeric_period_is_rejected(self):
        with self.assertRaises(ValueError):
            adjudicate(self.events, revocable_period=-3)


if __name__ == "__main__":
    unittest.main()
