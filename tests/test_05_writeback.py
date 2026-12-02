"""Write-back placement: deepest allowed bucket and block-number ordering."""

import unittest

from replay_oram import FILLER_BID, Block, ReplayORAM, make_payload


class TestDeepestWriteBack(unittest.TestCase):
    def test_block_lands_in_deepest_path_bucket_allowed_by_new_leaf(self):
        # D=3, K=2.  bid 10 is initially mapped to leaf 2 and stored in the
        # leaf bucket addr 9.  The tape reassigns it to leaf 3; leaves 2 and 3
        # share the depth-2 bucket addr 4 but differ at leaf level (addr 9
        # vs addr 10), and addr 10 is not on the read path.
        sess = ReplayORAM(
            depth=3,
            bucket_capacity=2,
            block_size=8,
            tape=[3],
            initial_blocks={10: make_payload(10, 8)},
            stash_capacity=8,
        )
        self.assertEqual(sess.position[10], 10 % 8)  # 2
        self.assertEqual([b.bid for b in sess.storage.buckets[9]],
                         [10, FILLER_BID])

        result = sess.read(10)
        self.assertEqual(result.answer.path_leaf, 2)
        self.assertEqual(
            [op.address for op in result.ops if op.phase == "read"],
            [0, 1, 4, 9],
        )
        self.assertEqual(sess.position[10], 3)

        # Deepest bucket ON THE PATH that is an ancestor of new leaf 3 is
        # the depth-2 bucket addr 4.
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[4]], [10, FILLER_BID]
        )
        # The old leaf-2 bucket addr 9 is rewritten with fillers only.
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[9]],
            [FILLER_BID, FILLER_BID],
        )
        # Root and depth-1 buckets stay filler.
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[0]],
            [FILLER_BID, FILLER_BID],
        )
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[1]],
            [FILLER_BID, FILLER_BID],
        )
        sess.assert_invariants()

    def test_same_depth_slots_are_ordered_by_block_number(self):
        # White-box setup: out-of-order staged blocks all mapped to leaf 3
        # (the leaf bucket addr 6 of a D=2 tree).  A decoy read of an
        # unknown bid walks exactly that path; write-back must sort slots.
        sess = ReplayORAM(
            depth=2,
            bucket_capacity=3,
            block_size=8,
            tape=[3],
            initial_blocks={},
            stash_capacity=16,
        )
        for bid in (7, 2, 5):
            sess.position[bid] = 3
        sess.stash = [
            Block(7, make_payload(7, 8)),
            Block(2, make_payload(2, 8)),
            Block(5, make_payload(5, 8)),
        ]

        result = sess.read(0)  # unknown -> decoy leaf 3
        leaf_write = [
            op for op in result.ops if op.phase == "write" and op.address == 6
        ][0]
        self.assertEqual(leaf_write.block_ids, (2, 5, 7))
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[6]], [2, 5, 7]
        )
        self.assertEqual(sess.stash, [])
        sess.assert_invariants()

    def test_bid_order_controls_which_blocks_fit_when_bucket_full(self):
        # K=2 with three eligible blocks: the two smallest block numbers
        # occupy the deepest bucket; the largest remains staged.
        sess = ReplayORAM(
            depth=2,
            bucket_capacity=2,
            block_size=8,
            tape=[3],
            initial_blocks={},
            stash_capacity=16,
        )
        for bid in (7, 2, 5):
            sess.position[bid] = 3
        sess.stash = [
            Block(7, make_payload(7, 8)),
            Block(2, make_payload(2, 8)),
            Block(5, make_payload(5, 8)),
        ]

        sess.read(0)
        leaf_write = [
            op for op in sess.storage.events
            if op.request_id == 0 and op.phase == "write" and op.address == 6
        ][0]
        # The two smallest bids win the deepest bucket (K=2).
        self.assertEqual(leaf_write.block_ids, (2, 5))
        self.assertEqual([b.bid for b in sess.storage.buckets[6]], [2, 5])
        # The displaced largest block cascades into the next allowed
        # shallower path bucket (depth-1 addr 2, subtree leaves 2-3).
        self.assertEqual(
            [b.bid for b in sess.storage.buckets[2]], [7, FILLER_BID]
        )
        self.assertEqual(sess.stash, [])
        sess.assert_invariants()

    def test_write_back_uses_full_stash_not_only_path_blocks(self):
        # A pre-existing staged block that is eligible for a path bucket is
        # also drained during write-back.
        sess = ReplayORAM(
            depth=1,
            bucket_capacity=2,
            block_size=8,
            tape=[0],
            initial_blocks={3: make_payload(3, 8)},  # 3 % 2 = 1 -> leaf 1
            stash_capacity=16,
        )
        # Seed an extra staged block mapped to leaf 0 (addr 1).
        extra = Block(1, make_payload(1, 8))
        sess.stash.append(extra)
        sess.position[1] = 0

        result = sess.read(3)  # path to leaf 1: [root 0, leaf1 addr 2]
        # Read sweeps bid 3 from addr 2; remap bid 3 -> tape leaf 0.
        self.assertEqual(result.answer.tape_leaves, (0,))
        # Deepest write at addr 2 (leaf1): nobody eligible now (both staged
        # blocks map to leaf 0 after remap / seeding).
        w_leaf1 = [o for o in result.ops if o.phase == "write" and o.address == 2][0]
        self.assertEqual(w_leaf1.block_ids, (FILLER_BID, FILLER_BID))
        # Root bucket (K=2) receives both, ordered by block number.
        w_root = [o for o in result.ops if o.phase == "write" and o.address == 0][0]
        self.assertEqual(w_root.block_ids, (1, 3))
        self.assertEqual(sess.stash, [])
        sess.assert_invariants()


if __name__ == "__main__":
    unittest.main()
