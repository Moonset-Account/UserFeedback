import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication import (
    BLOCKED,
    FINALIZABLE,
    FreezeReceiptRecorded,
    RecoveryRequested,
    SharedAuthenticator,
    adjudicate,
)
from recovery_adjudication.events import IdentityLinked, IdentityUnlinked


def _receipt(order_id, identity_id, start, end, seq):
    return FreezeReceiptRecorded(
        order_id=order_id, identity_id=identity_id, issuer_domain="d",
        start_ts=start, end_ts=end, ts=start, seq=seq,
    )


class CompetitionTests(unittest.TestCase):
    def _three_order_events(self):
        # Orders o1 (identities i1), o2 (i2), o3 (i3).
        # o1 and o2 share authenticator A1; o2 and o3 share A2;
        # o1 and o3 share nothing -> independent sets listed below.
        events = [
            RecoveryRequested(order_id="o1", account_id="a1",
                              request_domain="d", identities=("i1",),
                              ts=10, seq=0),
            RecoveryRequested(order_id="o2", account_id="a2",
                              request_domain="d", identities=("i2",),
                              ts=10, seq=1),
            RecoveryRequested(order_id="o3", account_id="a3",
                              request_domain="d", identities=("i3",),
                              ts=10, seq=2),
            _receipt("o1", "i1", 11, 40, 3),
            _receipt("o2", "i2", 11, 40, 4),
            _receipt("o3", "i3", 11, 40, 5),
        ]
        auths = [
            SharedAuthenticator("A1", ("i1", "i2")),
            SharedAuthenticator("A2", ("i2", "i3")),
        ]
        return events, auths

    def test_competition_graph_and_all_independent_sets(self):
        events, auths = self._three_order_events()
        result = adjudicate(events, auths, revocable_period=2, as_of=50)
        self.assertEqual(
            set(result.competition_edges), {("o1", "o2"), ("o2", "o3")}
        )
        combo_ids = [c.order_ids for c in result.combos]
        self.assertEqual(
            combo_ids,
            [
                ("o1",),
                ("o2",),
                ("o3",),
                ("o1", "o3"),  # the only conflict-free pair
            ],
        )
        by_members = {c.order_ids: c.is_maximal for c in result.combos}
        # On path o1-o2-o3 the singletons are not maximal (each can be
        # extended by a non-adjacent node); o1+o3 and {o2} are maximal.
        self.assertFalse(by_members[("o1",)])
        self.assertFalse(by_members[("o3",)])
        self.assertTrue(by_members[("o2",)])
        self.assertTrue(by_members[("o1", "o3")])
        # o1+o3 can complete together at max(12, 12) = 12.
        pair = next(c for c in result.combos if c.order_ids == ("o1", "o3"))
        self.assertEqual(pair.finalizable_at_ts, 12)

    def test_combo_time_is_max_of_member_instants(self):
        events, auths = self._three_order_events()
        # o3 needs to wait until 15 for its revocable window.
        events[2] = RecoveryRequested(
            order_id="o3", account_id="a3", request_domain="d",
            identities=("i3",), ts=10, seq=2, revocable_period=5,
        )
        result = adjudicate(events, auths, revocable_period=2, as_of=50)
        pair = next(c for c in result.combos if c.order_ids == ("o1", "o3"))
        self.assertEqual(pair.finalizable_at_ts, 15)

    def test_blocked_orders_are_excluded_from_combos(self):
        events, auths = self._three_order_events()
        # Drop o3's receipt: o3 becomes blocked, graph shrinks.
        events = events[:-1]
        result = adjudicate(events, auths, revocable_period=2, as_of=50)
        statuses = {d.order_id: d.status for d in result.decisions}
        self.assertEqual(statuses["o3"], BLOCKED)
        combo_ids = [c.order_ids for c in result.combos]
        self.assertNotIn(("o1", "o3"), combo_ids)
        # o1/o2 still compete.
        self.assertEqual(set(result.competition_edges), {("o1", "o2")})

    def test_no_competition_means_only_singletons(self):
        events = [
            RecoveryRequested(order_id="o1", account_id="a1",
                              request_domain="d", identities=("i1",),
                              ts=10, seq=0),
            RecoveryRequested(order_id="o2", account_id="a2",
                              request_domain="d", identities=("i2",),
                              ts=10, seq=1),
            _receipt("o1", "i1", 11, 40, 2),
            _receipt("o2", "i2", 11, 40, 3),
        ]
        result = adjudicate(events, [], revocable_period=2, as_of=50)
        self.assertEqual(result.competition_edges, ())
        # No edge: both singletons and the pair can be finalized together.
        self.assertEqual(
            [c.order_ids for c in result.combos],
            [("o1",), ("o2",), ("o1", "o2")],
        )
        pair = next(c for c in result.combos if c.order_ids == ("o1", "o2"))
        self.assertTrue(pair.is_maximal)

    def test_migrated_identity_brings_authenticator_into_competition(self):
        events = [
            RecoveryRequested(order_id="o1", account_id="a1",
                              request_domain="d", identities=("i1",),
                              ts=10, seq=0),
            RecoveryRequested(order_id="o2", account_id="a2",
                              request_domain="d", identities=("i2",),
                              ts=10, seq=1),
            # i3 migrates onto a1 during o1's freeze period.
            IdentityLinked(account_id="a1", identity_id="i3", ts=12, seq=2),
            _receipt("o1", "i1", 11, 40, 3),
            _receipt("o1", "i3", 13, 40, 4),
            _receipt("o2", "i2", 11, 40, 5),
        ]
        auths = [SharedAuthenticator("A9", ("i2", "i3"))]
        result = adjudicate(events, auths, revocable_period=1, as_of=50)
        # o1's replayed scope includes i3 and therefore touches A9.
        self.assertEqual(result.freeze_scopes["o1"], ("i1", "i3"))
        self.assertEqual(set(result.competition_edges), {("o1", "o2")})
        for d in result.decisions:
            self.assertEqual(d.status, FINALIZABLE)

    def test_unlinked_identity_still_requires_coverage_and_competes(self):
        events = [
            RecoveryRequested(order_id="o1", account_id="a1",
                              request_domain="d", identities=("i1", "i3"),
                              ts=10, seq=0),
            IdentityUnlinked(account_id="a1", identity_id="i3",
                             ts=11, seq=1),
            RecoveryRequested(order_id="o2", account_id="a2",
                              request_domain="d", identities=("i2",),
                              ts=10, seq=2),
            _receipt("o1", "i1", 11, 40, 3),
            # No receipt for i3 -> o1 blocked even though it was unlinked.
            _receipt("o2", "i2", 11, 40, 4),
        ]
        auths = [SharedAuthenticator("A9", ("i2", "i3"))]
        result = adjudicate(events, auths, revocable_period=1, as_of=50)
        d1 = next(d for d in result.decisions if d.order_id == "o1")
        self.assertEqual(d1.status, BLOCKED)
        self.assertIn("i3", d1.freeze_scope)


if __name__ == "__main__":
    unittest.main()
