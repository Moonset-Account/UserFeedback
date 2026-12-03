"""Generation roll-over: seq 0..7 exhaustion, clear records, confirmation
gating, watermark purge and dynamic neighbour loss."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync import Lab
from adj_sync.model import AckPayload, ClearMessage, ClearRef, LinkState, content_digest
from adj_sync.node import AdjState, StreamClearingError


def star_with_b_c():
    lab = Lab()
    a = lab.add_node("A")
    b = lab.add_node("B")
    c = lab.add_node("C")
    lab.add_link("A", "B", metric=10)
    lab.add_link("A", "C", metric=5)
    lab.connect("A", "B")
    lab.connect("A", "C")
    lab.pump_until_idle()
    return lab, a, b, c


def exhaust_to_clear(lab, origin="A", link_id="L1", peer="B", updates=8):
    """Publish seq 0..7; the next publish starts the clear."""
    ads = []
    for i in range(updates):
        ad, clear = lab.publish_update(origin, link_id, peer=peer, metric=i + 1)
        assert ad is not None and clear is None
        ads.append(ad)
    ad9, clear = lab.publish_update(origin, link_id, peer=peer, metric=99)
    assert ad9 is None and clear is not None
    return ads, clear


class ClearProcedureTests(unittest.TestCase):
    def test_exhaustion_publishes_clear_and_gates_next_generation(self):
        lab, a, b, c = star_with_b_c()
        ads, clear = exhaust_to_clear(lab)

        self.assertEqual([ad.seq for ad in ads], list(range(8)))
        self.assertEqual(clear.gen, 0)
        stream = a.streams[("A", "L1")]
        self.assertEqual(stream.phase, "clearing")
        self.assertEqual(stream.gen, 0)
        self.assertIsNotNone(stream.clear_wait)
        self.assertEqual(set(stream.clear_wait.awaiting), {"B", "C"})

        # While clearing, normal updates are rejected.
        with self.assertRaises(StreamClearingError):
            a.publish_origin(("A", "L1"), LinkState(peer="B", metric=1))

        # Clear messages are queued to both synchronized neighbours.
        self.assertEqual(
            {e.dst for e in lab.bus.pending(payload_type=ClearMessage)}, {"B", "C"}
        )

        # Deliver only B's clear processing + B ack, then release B's ack to A.
        cb = lab.bus.find(src="A", dst="B", payload_type=ClearMessage)
        lab.deliver(cb.id)
        b_ack = lab.bus.find(src="B", dst="A", payload_type=AckPayload)
        lab.deliver(b_ack.id)
        self.assertIsNotNone(stream.clear_wait)  # C still pending
        self.assertEqual(set(stream.clear_wait.confirmed), {"B"})

        # C confirms -> clear completes and generation 1 starts at seq 0.
        cc = lab.bus.find(src="A", dst="C", payload_type=ClearMessage)
        lab.deliver(cc.id)
        c_ack = lab.bus.find(src="C", dst="A", payload_type=AckPayload)
        lab.deliver(c_ack.id)
        self.assertEqual(stream.phase, "normal")
        self.assertEqual(stream.gen, 1)
        self.assertEqual(stream.seq_next, 0)
        self.assertIsNone(stream.clear_wait)

        ad1, clear2 = lab.publish_update("A", "L1", peer="B", metric=100)
        self.assertIsNone(clear2)
        self.assertEqual((ad1.gen, ad1.seq), (1, 0))
        self.assertEqual(ad1.digest, content_digest(
            "A", "L1", 1, 0, LinkState(peer="B", metric=100)))

    def test_clear_purges_old_generation_and_sets_watermark(self):
        lab, a, b, c = star_with_b_c()
        ads, clear = exhaust_to_clear(lab)
        lab.pump_until_idle()  # deliver clears + all acks + completion + ...
        # Note: pump also delivers the clear acks in queue order, completing
        # the clear; no gen1 ad was published, so state is gen1/seq_next=0.
        self.assertEqual(b.watermarks[("A", "L1")], 0)
        self.assertEqual(c.watermarks[("A", "L1")], 0)
        self.assertNotIn(("A", "L1"), b.lsdb)
        self.assertNotIn(("A", "L1"), c.lsdb)
        # Old gen-0 copies are gone from usable edges.
        self.assertEqual([e for e in lab.usable_edges("B") if e.link_id == "L1"], [])
        # A late gen-0 advertisement arriving after the watermark is rejected.
        stale = ads[-1]
        lab.inject_advertisement("B", stale, source="C")
        self.assertIn(stale, b.stale_ads_after_clear)
        self.assertNotIn(("A", "L1"), b.lsdb)

    def test_forged_clear_ack_digest_does_not_confirm(self):
        lab, a, b, c = star_with_b_c()
        ads, clear = exhaust_to_clear(lab)
        # Deliver the clear to C only; C's genuine ack is held by the bus? We
        # deliver the clear envelope but do not pump its ack.
        cc = lab.bus.find(src="A", dst="C", payload_type=ClearMessage)
        lab.deliver(cc.id)
        genuine_c_ack = lab.bus.find(src="C", dst="A", payload_type=AckPayload)
        # Replace ordering: send a forged clear ack with wrong digest from C.
        forged = AckPayload(target=ClearRef(
            origin="A", link_id="L1", gen=0, digest="0" * 16))
        env = lab.bus.send("C", "A", forged, note="forged-clear-ack")
        lab.deliver(env.id)
        stream = a.streams[("A", "L1")]
        self.assertEqual(len(a.mismatched_acks), 1)
        self.assertNotIn("C", stream.clear_wait.confirmed)
        # The genuine ack still completes the wait.
        lab.deliver(genuine_c_ack.id)
        # B has not processed the clear yet, so B's ack is still outstanding.
        self.assertIsNotNone(stream.clear_wait)
        cb = lab.bus.find(src="A", dst="B", payload_type=ClearMessage)
        lab.deliver(cb.id)
        b_ack = lab.bus.find(src="B", dst="A", payload_type=AckPayload)
        lab.deliver(b_ack.id)
        self.assertEqual(stream.gen, 1)

    def test_neighbor_loss_during_clear_removes_wait_member(self):
        lab, a, b, c = star_with_b_c()
        ads, clear = exhaust_to_clear(lab)
        # Deliver clear to B and C so both have records, but hold their acks.
        lab.deliver(lab.bus.find(src="A", dst="B", payload_type=ClearMessage).id)
        lab.deliver(lab.bus.find(src="A", dst="C", payload_type=ClearMessage).id)
        # B drops before its ack reaches A.
        lab.disconnect("A", "B")
        stream = a.streams[("A", "L1")]
        self.assertEqual(set(stream.clear_wait.awaiting), {"C"})
        # C confirms alone -> clear completes despite B's missing confirmation.
        c_ack = lab.bus.find(src="C", dst="A", payload_type=AckPayload)
        lab.deliver(c_ack.id)
        self.assertEqual(stream.gen, 1)
        self.assertIsNone(stream.clear_wait)

    def test_isolated_origin_completes_clear_vacuously(self):
        lab = Lab()
        a = lab.add_node("A")
        ads = []
        for i in range(8):
            ad, clear = lab.publish_update("A", "L1", peer="X", metric=i + 1)
            self.assertIsNotNone(ad)
            ads.append(ad)
        ad9, clear = lab.publish_update("A", "L1", peer="X", metric=99)
        self.assertIsNone(ad9)
        self.assertIsNotNone(clear)
        stream = a.streams[("A", "L1")]
        self.assertEqual(stream.gen, 1)
        self.assertEqual(stream.phase, "normal")
        self.assertEqual(stream.seq_next, 0)
        ad_next, clear2 = lab.publish_update("A", "L1", peer="X", metric=100)
        self.assertIsNone(clear2)
        self.assertEqual((ad_next.gen, ad_next.seq), (1, 0))

    def test_clear_record_digest_is_deterministic(self):
        from adj_sync.model import ClearRecord, clear_digest
        r1 = ClearRecord.make("A", "L1", 0)
        r2 = ClearRecord.make("A", "L1", 0)
        self.assertEqual(r1.digest, r2.digest)
        self.assertEqual(r1.digest, clear_digest("A", "L1", 0))
        self.assertNotEqual(r1.digest, ClearRecord.make("A", "L1", 1).digest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
