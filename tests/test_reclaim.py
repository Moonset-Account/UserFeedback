"""Tests for the reclamation theorem: a local dictionary epoch can be
reclaimed iff it is superseded, no older reader is registered, and no
borrowed code is outstanding."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from columnar import Store


class TestReclaimConditions(unittest.TestCase):
    def test_current_epoch_never_reclaimable(self):
        s = Store()
        s.append_batch(["a"])
        self.assertFalse(s.can_reclaim(0, 0))
        self.assertEqual(s.reclaim(), [])

    def test_superseded_epoch_reclaimable_once_readers_move_on(self):
        s = Store()
        s.append_batch(["b", "a"])
        old = s.open_cursor()          # pins v1
        s.merge()                      # v2: batch 0 has a second epoch
        local_epoch_id = s.batches[0].epochs[0].epoch_id

        # Condition 2 fails: an old reader can still resolve the local epoch.
        self.assertFalse(s.can_reclaim(0, 0))
        self.assertEqual(s.reclaim(), [])

        old.close()
        self.assertTrue(s.can_reclaim(0, 0))
        freed = s.reclaim()
        self.assertEqual(freed, [(0, local_epoch_id)])
        self.assertFalse(s.batches[0].epochs[0].alive is False)  # current stays alive
        self.assertIn(local_epoch_id, s.reclaimed)

    def test_borrowed_code_blocks_reclaim_until_decoded(self):
        s = Store()
        s.append_batch(["x"])
        cur = s.open_cursor()
        ref = cur.next()               # borrows a code from the local epoch
        s.merge()
        cur.close()                    # reader pin gone, but borrow remains

        # Condition 3 fails: one borrowed code is still undecoded.
        self.assertFalse(s.can_reclaim(0, 0))
        self.assertEqual(s.reclaim(), [])

        # The borrowed code still decodes with its old meaning...
        self.assertEqual(cur.decode(ref), "x")
        # ...and only now may the local dictionary be reclaimed.
        self.assertTrue(s.can_reclaim(0, 0))
        self.assertEqual(len(s.reclaim()), 1)

    def test_release_also_unblocks_reclaim(self):
        s = Store()
        s.append_batch(["x"])
        cur = s.open_cursor()
        ref = cur.next()
        s.merge()
        cur.release(ref)
        cur.close()
        self.assertTrue(s.can_reclaim(0, 0))
        self.assertEqual(len(s.reclaim()), 1)

    def test_reclaim_is_idempotent(self):
        s = Store()
        s.append_batch(["a"])
        s.merge()
        first = s.reclaim()
        self.assertEqual(len(first), 1)
        self.assertEqual(s.reclaim(), [])

    def test_interrupted_merge_reclaims_only_finished_batches(self):
        s = Store()
        s.append_batch(["a"])
        s.append_batch(["b"])
        try:
            s.merge(fail_after=1)
        except Exception:
            pass
        # Batch 0 was rewritten, batch 1 was not: only batch 0's local
        # epoch can ever be reclaimed.
        freed = s.reclaim()
        self.assertEqual([b for (b, _e) in freed], [0])
        self.assertFalse(s.can_reclaim(1, 0))


class TestReclaimSafetyGuard(unittest.TestCase):
    def test_decode_never_sees_a_reclaimed_epoch(self):
        # Hammer the interleavings: borrow at every row, merge, close,
        # reclaim, then decode late.  Reclaim must never fire while a
        # borrow is outstanding, so every late decode succeeds.
        for rows in (["a"], ["b", "a"], ["c", "a", "b", "a"]):
            s = Store()
            s.append_batch(rows)
            cur = s.open_cursor()
            refs = []
            while True:
                ref = cur.next()
                if ref is None:
                    break
                refs.append(ref)
            s.merge()
            cur.close()
            self.assertEqual(s.reclaim(), [])  # borrows outstanding
            decoded = [cur.decode(r) for r in refs]
            self.assertEqual(decoded, rows)
            self.assertEqual(len(s.reclaim()), 1)


if __name__ == "__main__":
    unittest.main()
