import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication.events import (
    IdentityLinked,
    IdentityUnlinked,
    RecoveryRequested,
)
from recovery_adjudication.replay import replay_freeze_scopes


class ReplayTests(unittest.TestCase):
    def _base_events(self):
        # Deliberately out of delivery order; replay must sort by (ts, seq).
        return [
            IdentityLinked(account_id="acct", identity_id="i2", ts=6, seq=2),
            IdentityUnlinked(account_id="acct", identity_id="i2", ts=8, seq=3),
            RecoveryRequested(
                order_id="o1",
                account_id="acct",
                request_domain="svc.example",
                identities=("i1",),
                ts=5,
                seq=1,
            ),
            IdentityLinked(account_id="acct", identity_id="i3", ts=9, seq=4),
        ]

    def test_scope_is_union_over_open_period(self):
        replay = replay_freeze_scopes(self._base_events())
        # i1 seeded, i2 linked then unlinked (must remain in union scope),
        # i3 linked afterwards.
        self.assertEqual(replay.scopes["o1"], ("i1", "i2", "i3"))
        # i2 must be gone from the *current* account linkage set.
        self.assertEqual(replay.current_links["acct"], {"i1", "i3"})

    def test_linkage_before_open_does_not_grow_scope(self):
        events = [
            IdentityLinked(account_id="acct", identity_id="early", ts=1, seq=0),
            RecoveryRequested(
                order_id="o1",
                account_id="acct",
                request_domain="d",
                identities=("i1",),
                ts=5,
                seq=1,
            ),
        ]
        replay = replay_freeze_scopes(events)
        self.assertEqual(replay.scopes["o1"], ("i1",))

    def test_linkage_affects_only_open_orders_of_same_account(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("x",), ts=1, seq=0,
            ),
            RecoveryRequested(
                order_id="o2", account_id="b", request_domain="d",
                identities=("y",), ts=2, seq=1,
            ),
            IdentityLinked(account_id="a", identity_id="z", ts=3, seq=2),
        ]
        replay = replay_freeze_scopes(events)
        self.assertEqual(replay.scopes["o1"], ("x", "z"))
        self.assertEqual(replay.scopes["o2"], ("y",))

    def test_unlink_never_shrinks_union_scope(self):
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("x", "y"), ts=1, seq=0,
            ),
            IdentityUnlinked(account_id="a", identity_id="y", ts=2, seq=1),
            IdentityLinked(account_id="a", identity_id="y", ts=3, seq=2),
        ]
        replay = replay_freeze_scopes(events)
        self.assertEqual(replay.scopes["o1"], ("x", "y"))

    def test_same_timestamp_uses_seq_ordering(self):
        events = [
            IdentityLinked(account_id="a", identity_id="late", ts=5, seq=2),
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("x",), ts=5, seq=1,
            ),
        ]
        replay = replay_freeze_scopes(events)
        self.assertEqual(replay.scopes["o1"], ("x", "late"))

    def test_duplicate_order_and_stray_unlink_raise_anomalies(self):
        anomalies = []
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("x",), ts=1, seq=0,
            ),
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("x",), ts=2, seq=1,
            ),
            IdentityUnlinked(account_id="a", identity_id="ghost", ts=3, seq=2),
        ]
        replay = replay_freeze_scopes(events, anomalies=anomalies)
        self.assertEqual(replay.scopes["o1"], ("x",))
        codes = {a.code for a in anomalies}
        self.assertEqual(codes, {"duplicate_order", "unlink_not_linked"})


if __name__ == "__main__":
    unittest.main()
