"""Same (origin, link, generation, sequence) with different content digests:
the node must record a conflict, quarantine the entry, exclude it from routing
and stop propagating either copy."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync import Lab
from adj_sync.model import Advertisement, LsaMessage, LinkState
from adj_sync.node import EntryStatus


def make_copy(metric: int, digest_override: str | None = None) -> Advertisement:
    return Advertisement.make(
        "A", "L1", gen=1, seq=0,
        state=LinkState(peer="B", metric=metric, up=True),
        digest_override=digest_override,
    )


class ConflictTests(unittest.TestCase):
    def test_divergent_same_gen_seq_records_conflict_and_quarantines(self):
        lab = Lab()
        x = lab.add_node("X")

        first = make_copy(metric=1)
        second = make_copy(metric=2)  # different content -> different digest
        self.assertNotEqual(first.digest, second.digest)

        lab.inject_advertisement("X", first, source="N1")
        self.assertEqual(x.lsdb[("A", "L1")].status, EntryStatus.ACTIVE)
        self.assertEqual(len(x.usable_edges()), 1)

        lab.inject_advertisement("X", second, source="N2")

        self.assertEqual(len(x.conflicts), 1)
        conflict = x.conflicts[0]
        self.assertEqual(conflict.gen, 1)
        self.assertEqual(conflict.seq, 0)
        self.assertEqual(conflict.first_digest, first.digest)
        self.assertEqual(conflict.second_digest, second.digest)
        # The entry is quarantined: neither copy remains usable.
        entry = x.lsdb[("A", "L1")]
        self.assertEqual(entry.status, EntryStatus.CONFLICTED)
        self.assertEqual(entry.conflict, conflict)
        self.assertEqual(x.usable_edges(), [])
        # Snapshot surfaces the conflict as a pending sync item.
        snap = lab.snapshot("X")
        self.assertTrue(any(p.kind == "conflict_quarantine" for p in snap.pending_sync))
        conflict_items = [p for p in snap.pending_sync if p.kind == "conflict_quarantine"]
        self.assertEqual(len(conflict_items), 1)
        self.assertIn(first.digest, str(conflict_items[0].detail))
        self.assertIn(second.digest, str(conflict_items[0].detail))

    def test_conflict_revokes_queued_flood_and_blocks_both_copies(self):
        lab = Lab()
        x = lab.add_node("X")
        z = lab.add_node("Z")
        lab.add_link("X", "Z")
        lab.connect("X", "Z")
        lab.pump_until_idle()  # X-Z synced

        first = make_copy(metric=1)
        second = make_copy(metric=2)

        # First copy arrives at X and is flooded toward Z, but we do not pump
        # the X->Z flood envelope yet.
        lab.inject_advertisement("X", first, source="N1")
        queued_to_z = [
            e for e in lab.bus.pending(src="X", dst="Z", payload_type=LsaMessage)
        ]
        self.assertEqual(len(queued_to_z), 1)
        self.assertEqual(queued_to_z[0].payload.ad.digest, first.digest)

        # Second divergent copy triggers conflict handling.
        lab.inject_advertisement("X", second, source="N2")

        # The first-copy flood was cancelled; the second copy was never flooded.
        self.assertTrue(queued_to_z[0].cancelled)
        pending_to_z = [
            e for e in lab.bus.pending(src="X", dst="Z", payload_type=LsaMessage)
        ]
        self.assertEqual(pending_to_z, [])
        # Z never received either copy.
        self.assertNotIn(("A", "L1"), z.lsdb)
        delivered_to_z = [
            e for e in lab.bus.all_messages()
            if e.dst == "Z" and isinstance(e.payload, LsaMessage) and e.delivered
        ]
        self.assertEqual(delivered_to_z, [])
        # A pump must not resurrect the cancelled envelope.
        self.assertEqual(lab.pump(), 0)
        self.assertNotIn(("A", "L1"), z.lsdb)

    def test_identical_duplicate_does_not_conflict(self):
        lab = Lab()
        x = lab.add_node("X")
        ad = make_copy(metric=1)
        lab.inject_advertisement("X", ad, source="N1")
        lab.inject_advertisement("X", ad, source="N2")  # exact same triple+digest
        self.assertEqual(x.conflicts, [])
        self.assertEqual(x.lsdb[("A", "L1")].status, EntryStatus.ACTIVE)
        self.assertEqual(x.lsdb[("A", "L1")].sources, {"N1", "N2"})
        self.assertEqual(len(x.usable_edges()), 1)

    def test_conflict_isolates_other_streams(self):
        lab = Lab()
        x = lab.add_node("X")
        bad1 = make_copy(metric=1)
        bad2 = make_copy(metric=2)
        good = Advertisement.make(
            "B", "L9", gen=0, seq=3,
            state=LinkState(peer="Y", metric=4, up=True),
        )
        lab.inject_advertisement("X", bad1, source="N1")
        lab.inject_advertisement("X", bad2, source="N2")
        lab.inject_advertisement("X", good, source="N3")

        self.assertEqual(len(x.conflicts), 1)
        edges = {(e.source, e.link_id): e for e in x.usable_edges()}
        self.assertNotIn(("A", "L1"), edges)
        self.assertIn(("B", "L9"), edges)
        self.assertEqual(edges[("B", "L9")].seq, 3)

    def test_summary_digest_divergence_leads_to_conflict_on_full_copy(self):
        """A peer summary advertising the same gen/seq with another digest
        makes the node request the full copy; ingestion then quarantines."""
        lab = Lab()
        x = lab.add_node("X")
        y = lab.add_node("Y")
        lab.add_link("X", "Y")
        lab.connect("X", "Y")
        lab.pump_until_idle()

        # X already holds copy d1.
        first = make_copy(metric=1)
        lab.inject_advertisement("X", first, source="external")
        # Y's summary claims g1s0 with a divergent digest (as if Y holds d2).
        second = make_copy(metric=2)
        from adj_sync.model import Summary
        summary = Summary(refs=(second.ref(),))
        env = lab.bus.send("Y", "X", summary)
        lab.deliver(env.id)
        # X should have sent a request for the divergent ref...
        reqs = lab.bus.pending(src="X", dst="Y")
        self.assertTrue(any(type(e.payload).__name__ == "SyncRequest" for e in reqs))
        # ...and Y answers with the full d2 copy when the request is delivered.
        req_env = [e for e in reqs if type(e.payload).__name__ == "SyncRequest"][0]
        # Y has no such ad in its own LSDB in this synthetic setup, so inject
        # the response directly the way a peer would send an LsaMessage.
        from adj_sync.model import LsaMessage as LM
        resp = lab.bus.send("Y", "X", LM(ad=second))
        lab.deliver(resp.id)
        self.assertEqual(len(x.conflicts), 1)
        self.assertEqual(x.lsdb[("A", "L1")].status, EntryStatus.CONFLICTED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
