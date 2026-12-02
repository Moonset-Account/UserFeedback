"""Boundary: queries for nonexistent blocks must walk the tape decoy path."""

import unittest

from replay_oram import FILLER_BID, ReplayORAM, make_payload


class TestDecoyPath(unittest.TestCase):
    def test_missing_block_on_empty_tree_uses_tape_decoy(self):
        sess = ReplayORAM(
            depth=2,
            bucket_capacity=2,
            block_size=8,
            tape=[3, 0, 1],
            initial_blocks={},
            stash_capacity=8,
        )
        before = sess.fingerprint()
        result = sess.read(99)

        # Client result: not found, no payload.
        self.assertFalse(result.found)
        self.assertIsNone(result.data)
        ans = result.answer
        self.assertTrue(ans.decoy)
        self.assertEqual(ans.bid, 99)
        # The decoy leaf is exactly the next tape symbol.
        self.assertEqual(ans.path_leaf, 3)
        self.assertEqual(ans.tape_leaves, (3,))
        self.assertEqual(sess.tape.cursor, 1)
        # No position mapping is created for a nonexistent query.
        self.assertEqual(sess.position, {})
        self.assertEqual(sess.stash, [])

        # Storage still sees a complete root-to-leaf path and write-back.
        self.assertEqual(
            result.sequence,
            (("R", 0), ("R", 2), ("R", 6),
             ("W", 6), ("W", 2), ("W", 0)),
        )
        for op in result.ops:
            self.assertEqual(op.block_ids, (FILLER_BID, FILLER_BID))

        # The request rewrote identical filler images; state fingerprint
        # differs only by tape cursor (the tree was all filler).
        self.assertNotEqual(before, sess.fingerprint())
        self.assertEqual(sess.fingerprint()[3], 1)
        sess.assert_invariants()

    def test_decoy_consumes_one_symbol_then_known_request_continues_tape(self):
        sess = ReplayORAM(
            depth=2,
            bucket_capacity=2,
            block_size=8,
            tape=[3, 1],
            initial_blocks={0: make_payload(0, 8)},
            stash_capacity=8,
        )
        # Initial mapping: bid 0 -> leaf 0 -> bucket addr 3.
        self.assertEqual(sess.position[0], 0)
        self.assertEqual([b.bid for b in sess.storage.buckets[3]], [0, FILLER_BID])

        miss = sess.read(99)
        self.assertFalse(miss.found)
        self.assertEqual(miss.answer.path_leaf, 3)   # tape[0] decoy
        self.assertEqual(sess.tape.cursor, 1)
        # The decoy path [0,2,6] does not contain bid 0 (at addr 3).
        self.assertEqual([b.bid for b in sess.stash], [])

        known = sess.read(0)
        self.assertTrue(known.found)
        self.assertEqual(known.answer.path_leaf, 0)  # old position map leaf
        self.assertEqual(known.answer.tape_leaves, (1,))  # tape[1] new leaf
        self.assertEqual(sess.tape.cursor, 2)
        self.assertEqual(sess.position[0], 1)          # remapped to tape leaf 1
        # Write-back along old path [0,1,3]: bid 0 (new leaf 1) is allowed
        # at depth-1 bucket addr 1 (subtree leaves 0,1) and lands there.
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[1]], [0, FILLER_BID]
        )
        sess.assert_invariants()

    def test_decoy_trace_shape_matches_normal_request(self):
        sess = ReplayORAM(
            depth=3, bucket_capacity=3, block_size=8,
            tape=[5], initial_blocks={1: make_payload(1, 8)},
            stash_capacity=8,
        )
        miss = sess.read(4242)
        self.assertEqual(len(miss.ops), 8)  # (D+1) reads + (D+1) writes
        markers = [m for m, _ in miss.sequence]
        self.assertEqual(markers, ["R"] * 4 + ["W"] * 4)
        read_addrs = [a for m, a in miss.sequence if m == "R"]
        self.assertEqual(read_addrs, [0, 2, 5, 12])  # path to leaf 5
        write_addrs = [a for m, a in miss.sequence if m == "W"]
        self.assertEqual(write_addrs, list(reversed(read_addrs)))


if __name__ == "__main__":
    unittest.main()
