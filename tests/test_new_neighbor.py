"""New adjacency behaviour: summary exchange, clear-watermark catch-up,
in-use advertisement fill-in, and the SYNCED forwarding gate."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync import Lab
from adj_sync.model import (
    Advertisement,
    ClearMessage,
    LsaMessage,
    LinkState,
    Summary,
    Watermark,
)
from adj_sync.node import AdjState, LsaEntry


class NewNeighborTests(unittest.TestCase):
    def _advance_stream_past_clear_and_gen1(self, lab):
        a = lab.nodes["A"]
        for i in range(8):
            ad, clear = lab.publish_update("A", "L1", peer="B", metric=i + 1)
            self.assertIsNotNone(ad)
        _, clear = lab.publish_update("A", "L1", peer="B", metric=99)
        self.assertIsNotNone(clear)
        lab.pump_until_idle()  # B/C-style peers confirm and clear completes
        # No peers exist in this helper? Caller adds the first peer before.
        ad1, _ = lab.publish_update("A", "L1", peer="B", metric=100)
        self.assertEqual((ad1.gen, ad1.seq), (1, 0))
        lab.pump_until_idle()
        return clear, ad1

    def test_fresh_neighbor_gets_watermark_and_inuse_ad_via_summary(self):
        lab = Lab()
        a = lab.add_node("A")
        # Old neighbour B lives through the whole roll-over.
        b = lab.add_node("B")
        lab.add_link("A", "B")
        lab.connect("A", "B")
        lab.pump_until_idle()
        clear, ad1 = self._advance_stream_past_clear_and_gen1(lab)

        # Brand-new neighbour D joins after generation 1 is active.
        d = lab.add_node("D")
        lab.add_link("A", "D")
        lab.connect("A", "D")
        lab.pump_until_idle()

        self.assertEqual(a.adj["D"].state, AdjState.SYNCED)
        self.assertEqual(d.adj["A"].state, AdjState.SYNCED)
        # Clear watermark was delivered inside the summary (no Clear record
        # was ever sent to D because it joined after the clear).
        self.assertEqual(d.watermarks[("A", "L1")], 0)
        self.assertEqual(d.watermark_digests[("A", "L1")], clear.digest)
        self.assertFalse(
            any(e.dst == "D" and isinstance(e.payload, ClearMessage)
                for e in lab.bus.all_messages())
        )
        # In-use generation-1 advertisement was requested and filled in.
        entry = d.lsdb[("A", "L1")]
        self.assertEqual((entry.ad.gen, entry.ad.seq, entry.ad.digest),
                         (1, 0, ad1.digest))
        edges = d.usable_edges()
        self.assertEqual([(e.source, e.link_id, e.gen, e.seq) for e in edges],
                         [("A", "L1", 1, 0)])
        # Snapshot shows no outstanding sync items after convergence.
        self.assertEqual(lab.snapshot("D").pending_sync, [])

    def test_summary_watermark_purges_stale_generation_locally(self):
        lab = Lab()
        lab.add_node("A")
        d = lab.add_node("D")
        # A real (un-pumped) adjacency exists so the summary is accepted.
        lab.connect("A", "D")
        # Seed D with a stale gen-0 copy as if it learned it before the clear.
        stale = Advertisement.make("A", "L1", 0, 7, LinkState(peer="B", metric=8))
        d.lsdb[("A", "L1")] = LsaEntry(ad=stale, first_seen_tick=0, last_seen_tick=0)
        self.assertEqual(len(d.usable_edges()), 1)

        # A summary carrying watermark g0 must purge the stale entry.
        summary = Summary(watermarks=(Watermark("A", "L1", 0, "deadbeef"),))
        env = lab.bus.send("A", "D", summary)
        lab.deliver(env.id)
        self.assertEqual(d.watermarks[("A", "L1")], 0)
        self.assertEqual(d.watermark_digests[("A", "L1")], "deadbeef")
        self.assertNotIn(("A", "L1"), d.lsdb)
        self.assertEqual(d.usable_edges(), [])

    def test_forwarding_gate_only_synced_neighbors_receive_flood(self):
        lab = Lab()
        a = lab.add_node("A")
        b = lab.add_node("B")
        lab.add_link("A", "B")
        # Bring the adjacency up but do NOT pump: both sides stay EXCHANGING.
        lab.connect("A", "B")
        self.assertEqual(a.adj["B"].state, AdjState.EXCHANGING)

        ad0, _ = lab.publish_update("A", "L1", peer="B", metric=1)
        # The update published during EXCHANGING is not flooded immediately.
        queued_lsa = [
            e for e in lab.bus.pending(src="A", dst="B", payload_type=LsaMessage)
        ]
        self.assertEqual(queued_lsa, [])
        # Only the two connect summaries are queued on the A->B direction?
        # (A's summary is A->B; B's summary is B->A.)
        self.assertEqual(
            len(lab.bus.pending(src="A", dst="B", payload_type=Summary)), 1
        )

        # Drain the exchange: the sync-boundary re-summary closes the window
        # and B catches the update via request/response.
        lab.pump_until_idle()
        self.assertEqual(a.adj["B"].state, AdjState.SYNCED)
        self.assertEqual(b.adj["A"].state, AdjState.SYNCED)
        self.assertIn(("A", "L1"), b.lsdb)
        self.assertEqual(b.lsdb[("A", "L1")].ad.seq, 0)

        # A subsequent update is flooded directly now that the adjacency is
        # SYNCED.
        ad1, _ = lab.publish_update("A", "L1", peer="B", metric=2)
        lab.pump_until_idle()
        self.assertEqual(b.lsdb[("A", "L1")].ad.seq, 1)
        self.assertEqual(b.lsdb[("A", "L1")].ad.digest, ad1.digest)

    def test_reconnecting_neighbor_runs_fresh_incarnation_sync(self):
        lab = Lab()
        a = lab.add_node("A")
        b = lab.add_node("B")
        lab.add_link("A", "B")
        lab.connect("A", "B")
        lab.pump_until_idle()
        ad, _ = lab.publish_update("A", "L1", peer="B", metric=7)
        lab.pump_until_idle()
        self.assertEqual(a.adj["B"].incarnation, 1)

        lab.disconnect("A", "B")
        self.assertEqual(a.adj["B"].state, AdjState.DOWN)
        lab.reconnect("A", "B")
        self.assertEqual(a.adj["B"].incarnation, 2)
        self.assertEqual(b.adj["A"].incarnation, 2)
        lab.pump_until_idle()
        self.assertEqual(a.adj["B"].state, AdjState.SYNCED)
        self.assertEqual(b.lsdb[("A", "L1")].ad.digest, ad.digest)
        # No duplicate conflict from re-converging on the same digest.
        self.assertEqual(b.conflicts, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
