"""Normal synchronization scenarios: propagation, seq increments 0..7,
digest-bound acknowledgements, snapshots and SPF route computation."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync import Lab
from adj_sync.model import (
    AckPayload,
    Advertisement,
    LsaMessage,
    LsaRef,
    LinkState,
    content_digest,
)
from adj_sync.node import AdjState, EntryStatus
from adj_sync.routing import spf, RouteEdge


def connected_pair(metric_ab=10, metric_ba=10):
    lab = Lab()
    a = lab.add_node("A")
    b = lab.add_node("B")
    lab.add_link("A", "B", metric=metric_ab)
    lab.connect("A", "B")
    lab.pump_until_idle()
    assert a.adj["B"].state == AdjState.SYNCED
    assert b.adj["A"].state == AdjState.SYNCED
    return lab, a, b


class DigestTests(unittest.TestCase):
    def test_digest_binds_content_and_identity(self):
        s1 = LinkState(peer="B", metric=1, up=True)
        d1 = content_digest("A", "L1", 0, 0, s1)
        d1_again = content_digest("A", "L1", 0, 0, s1)
        self.assertEqual(d1, d1_again)
        # Different metric -> different digest.
        d2 = content_digest("A", "L1", 0, 0, LinkState(peer="B", metric=2, up=True))
        self.assertNotEqual(d1, d2)
        # Different seq / generation / link / origin -> different digest.
        self.assertNotEqual(d1, content_digest("A", "L1", 0, 1, s1))
        self.assertNotEqual(d1, content_digest("A", "L1", 1, 0, s1))
        self.assertNotEqual(d1, content_digest("A", "L2", 0, 0, s1))
        self.assertNotEqual(d1, content_digest("C", "L1", 0, 0, s1))
        # Down state changes digest too.
        self.assertNotEqual(d1, content_digest("A", "L1", 0, 0, LinkState(peer="B", up=False)))


class BasicPropagationTests(unittest.TestCase):
    def test_eight_updates_use_seq_zero_to_seven_and_propagate(self):
        lab, a, b = connected_pair()
        digests = []
        for seq in range(8):
            ad, clear = lab.publish_update("A", "L1", peer="B", metric=seq + 1)
            self.assertIsNone(clear)
            self.assertEqual(ad.gen, 0)
            self.assertEqual(ad.seq, seq)
            digests.append(ad.digest)
            lab.pump_until_idle()

        self.assertEqual(len(set(digests)), 8)  # metrics all differ
        # B converged on the seq-7 copy.
        entry = b.lsdb[("A", "L1")]
        self.assertEqual(entry.status, EntryStatus.ACTIVE)
        self.assertEqual(entry.ad.gen, 0)
        self.assertEqual(entry.ad.seq, 7)
        self.assertEqual(entry.ad.digest, digests[-1])
        self.assertEqual(entry.ad.state.metric, 8)
        # A's history retains every published generation/seq for ack checks.
        self.assertEqual([ad.seq for ad in a.streams[("A", "L1")].history], list(range(8)))
        # Every LSA was acknowledged by B with the exact triple.
        for ad in a.streams[("A", "L1")].history:
            self.assertIn(ad.ref(), a.ack_ledger)
            self.assertIn("B", a.ack_ledger[ad.ref()])
        # Snapshots report the usable edge and no pending items once drained.
        snap_b = lab.snapshot("B")
        self.assertEqual([(e.source, e.target, e.gen, e.seq) for e in snap_b.edges],
                         [("A", "B", 0, 7)])
        self.assertEqual(snap_b.pending_sync, [])
        self.assertEqual(lab.bus_summary()["pending"], 0)

    def test_three_node_flood_and_forwarding(self):
        lab = Lab()
        a = lab.add_node("A")
        b = lab.add_node("B")
        c = lab.add_node("C")
        lab.add_link("A", "B")
        lab.add_link("B", "C")
        lab.connect("A", "B")
        lab.connect("B", "C")
        lab.pump_until_idle()
        # A originates a link to B; B must forward it to C (B is synced to C).
        ad, _ = lab.publish_update("A", "L-AB", peer="B", metric=3)
        lab.pump_until_idle()
        self.assertIn(("A", "L-AB"), c.lsdb)
        self.assertEqual(c.lsdb[("A", "L-AB")].ad.state.peer, "B")
        # B's flood envelope to C exists and was delivered.
        self.assertTrue(
            any(
                isinstance(e.payload, LsaMessage) and e.payload.ad.digest == ad.digest
                for e in lab.bus.all_messages()
                if e.dst == "C" and e.delivered
            )
        )

    def test_ack_must_match_triple_and_digest(self):
        lab, a, b = connected_pair()
        ad, _ = lab.publish_update("A", "L1", peer="B", metric=1)
        lab.pump_until_idle()
        ref = ad.ref()
        # Unknown reference -> invalid ack recorded, no ledger entry.
        unknown = AckPayload(target=LsaRef(
            origin="A", link_id="L1", gen=2, seq=0, digest="0" * 16))
        env = lab.bus.send("B", "A", unknown, note="forged-unknown")
        lab.deliver(env.id)
        self.assertEqual(len(a.invalid_acks), 1)
        self.assertEqual(a.invalid_acks[0].reason, "unknown-reference")

        # Known identity (g0 s0) but wrong content digest -> mismatch, ignored.
        bad_digest = AckPayload(target=LsaRef(
            origin="A", link_id="L1", gen=ref.gen, seq=ref.seq, digest="f" * 16))
        env2 = lab.bus.send("B", "A", bad_digest, note="forged-mismatch")
        lab.deliver(env2.id)
        self.assertEqual(len(a.mismatched_acks), 1)
        self.assertEqual(a.mismatched_acks[0].reason, "digest-mismatch")
        # The genuine ack ledger still holds the real digest, not the forged one.
        self.assertIn(ref, a.ack_ledger)
        self.assertNotIn(LsaRef("A", "L1", 0, 0, "f" * 16), a.ack_ledger)

    def test_tampered_advertisement_self_digest_check_rejected(self):
        lab = Lab()
        x = lab.add_node("X")
        bad = Advertisement.make(
            "A", "L1", 0, 0, LinkState(peer="Y", metric=1),
            digest_override="deadbeefdeadbeef",
        )
        lab.inject_advertisement("X", bad, source="Z")
        self.assertNotIn(("A", "L1"), x.lsdb)
        self.assertTrue(lab.events_of("tampered_advertisement", node="X"))


class RoutingTests(unittest.TestCase):
    def test_spf_directed_and_undirected(self):
        edges = [
            RouteEdge("A", "B", 10),
            RouteEdge("B", "A", 10),
            RouteEdge("B", "C", 5),
            RouteEdge("C", "B", 5),
            RouteEdge("A", "C", 100),
        ]
        table = spf(edges, "A")
        self.assertEqual(table.dist["C"], 15)  # A->B 10 + B->C 5 beats 100
        self.assertEqual(table.next_hop["C"], "B")
        self.assertEqual(table.path["C"], ["A", "B", "C"])

    def test_snapshot_edges_drive_lab_routes_and_down_link_removes_path(self):
        lab, a, b = connected_pair(metric_ab=10)
        # Only A originates the link L-AB describing the A<->B point link.
        ad0, _ = lab.publish_update("A", "L-AB", peer="B", metric=10)
        lab.pump_until_idle()
        rt_b = lab.routes("B")  # undirected expansion uses A's advertised edge
        self.assertEqual(rt_b.dist["A"], 10)
        self.assertEqual(rt_b.next_hop["A"], "A")

        # A announces the link down with the next sequence number.
        down, _ = lab.publish_update("A", "L-AB", peer="B", metric=10, up=False)
        self.assertEqual((down.gen, down.seq), (0, 1))
        lab.pump_until_idle()

        snap_b = lab.snapshot("B")
        l_ab = [r for r in snap_b.lsdb if r["link_id"] == "L-AB"][0]
        self.assertEqual(l_ab["up"], False)
        self.assertEqual(l_ab["status"], "active")  # newer copy supersedes, still active
        self.assertFalse(any(e.link_id == "L-AB" and e.up for e in snap_b.edges))
        # With the only incident edge marked down, B has no route to A.
        rt_b2 = lab.routes("B")
        self.assertEqual(set(rt_b2.dist), {"B"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
