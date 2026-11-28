"""End-to-end synthetic scenario: interleaved services, migration, stale
revocation, domain rejection and authenticator competition in one log."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication import (
    BLOCKED,
    FINALIZABLE,
    REVOKED,
    FreezeReceiptRecorded,
    IdentityLinked,
    IdentityUnlinked,
    RecoveryRequested,
    RecoveryRevoked,
    SharedAuthenticator,
    adjudicate,
    replay_freeze_scopes,
)


class EndToEndTests(unittest.TestCase):
    def test_interleaved_synthetic_log(self):
        events = [
            # --- order o1 on acct-1, domain idp-a -------------------------
            RecoveryRequested(
                order_id="o1", account_id="acct-1",
                request_domain="idp-a", identities=("id-1",),
                ts=100, seq=1,
            ),
            # stale revocation: predates o1 (off-by-one boundary).
            RecoveryRevoked(order_id="o1", ts=99, seq=2),
            # migration during freeze period: id-2 joins, then leaves.
            IdentityLinked(account_id="acct-1", identity_id="id-2",
                           ts=105, seq=3),
            IdentityUnlinked(account_id="acct-1", identity_id="id-2",
                             ts=108, seq=4),
            # receipts, one delivered late and out of order.
            FreezeReceiptRecorded(
                order_id="o1", identity_id="id-2",
                issuer_domain="idp-a", start_ts=106, end_ts=160,
                ts=140, seq=8,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="id-1",
                issuer_domain="idp-a", start_ts=102, end_ts=180,
                ts=110, seq=5,
            ),
            # forged-domain receipt for id-1: must be ignored (duplicate ok
            # because the valid receipt already exists).
            FreezeReceiptRecorded(
                order_id="o1", identity_id="id-1",
                issuer_domain="idp-evil", start_ts=102, end_ts=180,
                ts=111, seq=6,
            ),

            # --- order o2 on acct-2, domain idp-b, revoked ----------------
            RecoveryRequested(
                order_id="o2", account_id="acct-2",
                request_domain="idp-b", identities=("id-3",),
                ts=101, seq=7,
            ),
            RecoveryRevoked(order_id="o2", ts=103, seq=9),  # window [101,111)
            FreezeReceiptRecorded(
                order_id="o2", identity_id="id-3",
                issuer_domain="idp-b", start_ts=102, end_ts=180,
                ts=104, seq=10,
            ),

            # --- order o3: two identities whose windows barely overlap ----
            RecoveryRequested(
                order_id="o3", account_id="acct-3",
                request_domain="idp-c", identities=("id-4", "id-5"),
                ts=100, seq=11,
            ),
            FreezeReceiptRecorded(
                order_id="o3", identity_id="id-4",
                issuer_domain="idp-c", start_ts=120, end_ts=130,
                ts=121, seq=12,
            ),
            FreezeReceiptRecorded(
                order_id="o3", identity_id="id-5",
                issuer_domain="idp-c", start_ts=125, end_ts=140,
                ts=126, seq=13,
            ),
        ]
        auths = [
            # o1 (id-1,id-2) and o2 (id-3) share T1; o3 is independent.
            SharedAuthenticator("T1", ("id-1", "id-3")),
            SharedAuthenticator("T2", ("id-2", "id-9")),
        ]

        # Replay view first: freeze scopes derived from raw events.
        replay = replay_freeze_scopes(events)
        self.assertEqual(replay.scopes["o1"], ("id-1", "id-2"))
        self.assertEqual(replay.scopes["o2"], ("id-3",))
        self.assertEqual(replay.scopes["o3"], ("id-4", "id-5"))

        result = adjudicate(
            events, shared_authenticators=auths,
            revocable_period=10, as_of=200,
        )
        by_id = {d.order_id: d for d in result.decisions}

        # o1: not_before = 110; common coverage [106,160); earliest = 110.
        self.assertEqual(by_id["o1"].status, FINALIZABLE)
        self.assertEqual(by_id["o1"].earliest_finalizable_ts, 110)
        self.assertEqual(by_id["o1"].freeze_scope, ("id-1", "id-2"))

        # o2 revoked in window; o3 finalizable at max(110, 125) = 125.
        self.assertEqual(by_id["o2"].status, REVOKED)
        self.assertEqual(by_id["o3"].status, FINALIZABLE)
        self.assertEqual(by_id["o3"].earliest_finalizable_ts, 125)
        self.assertEqual(by_id["o3"].common_windows, ((125, 130),))

        # Competition only among finalizable orders: o2 is revoked, so no edge.
        self.assertEqual(result.competition_edges, ())
        # o1 and o3 share no authenticator: they can be finalized together.
        self.assertEqual(
            [c.order_ids for c in result.combos],
            [("o1",), ("o3",), ("o1", "o3")],
        )

        codes = {a.code for a in result.anomalies}
        self.assertIn("stale_revocation", codes)
        self.assertIn("domain_mismatch", codes)

    def test_boundary_half_open_semantics_end_to_end(self):
        # Coverage ends exactly at not_before: half-open => not finalizable.
        events = [
            RecoveryRequested(
                order_id="o1", account_id="a", request_domain="d",
                identities=("i1",), ts=10, seq=0,
            ),
            FreezeReceiptRecorded(
                order_id="o1", identity_id="i1", issuer_domain="d",
                start_ts=11, end_ts=15, ts=12, seq=1,
            ),
        ]
        blocked = adjudicate(events, revocable_period=5, as_of=50)
        self.assertEqual(blocked.decisions[0].status, BLOCKED)

        # One time unit longer => finalizable exactly at the boundary.
        events[1] = FreezeReceiptRecorded(
            order_id="o1", identity_id="i1", issuer_domain="d",
            start_ts=11, end_ts=16, ts=12, seq=1,
        )
        ok = adjudicate(events, revocable_period=5, as_of=50)
        self.assertEqual(ok.decisions[0].status, FINALIZABLE)
        self.assertEqual(ok.decisions[0].earliest_finalizable_ts, 15)


if __name__ == "__main__":
    unittest.main()
