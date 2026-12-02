"""Exact storage-side bucket read/write sequences and physical addresses."""

import unittest

from replay_oram import FILLER_BID, ReplayORAM, make_payload


class TestExactTrace(unittest.TestCase):
    def setUp(self):
        self.sess = ReplayORAM(
            depth=2,
            bucket_capacity=2,
            block_size=16,
            tape=[0, 1, 2, 3, 0, 2, 1, 3],
            initial_blocks={i: make_payload(i, 16) for i in range(6)},
            stash_capacity=16,
        )

    def test_initial_provisioning_trace(self):
        init_ops = [op for op in self.sess.storage.events if op.request_id == -1]
        self.assertEqual(len(init_ops), 7)  # every bucket written once
        self.assertEqual([op.address for op in init_ops], list(range(7)))
        self.assertTrue(all(op.phase == "init_write" for op in init_ops))
        # Exact initial slot images in physical address order.
        expected_ids = [
            (FILLER_BID, FILLER_BID),  # addr 0 root
            (FILLER_BID, FILLER_BID),  # addr 1 depth-1 left
            (FILLER_BID, FILLER_BID),  # addr 2 depth-1 right
            (0, 4),                    # addr 3 leaf 0
            (1, 5),                    # addr 4 leaf 1
            (2, FILLER_BID),           # addr 5 leaf 2
            (3, FILLER_BID),           # addr 6 leaf 3
        ]
        self.assertEqual([op.block_ids for op in init_ops], expected_ids)

    def test_first_read_exact_bucket_sequence(self):
        result = self.sess.read(3)

        # Client view.
        self.assertTrue(result.found)
        self.assertEqual(result.data, make_payload(3, 16))
        self.assertEqual(result.answer.path_leaf, 3)
        self.assertEqual(result.answer.tape_leaves, (0,))  # tape[0] new leaf

        # Storage view: exact ops with physical addresses and slot ids.
        actual = [
            (op.seq, op.phase, op.depth, op.address, op.block_ids)
            for op in result.ops
        ]
        expected = [
            (7, "read", 0, 0, (FILLER_BID, FILLER_BID)),
            (8, "read", 1, 2, (FILLER_BID, FILLER_BID)),
            (9, "read", 2, 6, (3, FILLER_BID)),
            (10, "write", 2, 6, (FILLER_BID, FILLER_BID)),
            (11, "write", 1, 2, (FILLER_BID, FILLER_BID)),
            (12, "write", 0, 0, (3, FILLER_BID)),
        ]
        self.assertEqual(actual, expected)

        # The write events are exactly the post-write bucket images.
        for op in result.ops:
            if op.phase == "write":
                self.assertEqual(
                    tuple(b.bid for b in self.sess.storage.buckets[op.address]),
                    op.block_ids,
                )

        # Global storage log contains init + this request in recording order.
        self.assertEqual(
            self.sess.storage.compact_sequence(),
            [("I", a) for a in range(7)]
            + [("R", 0), ("R", 2), ("R", 6),
               ("W", 6), ("W", 2), ("W", 0)],
        )
        self.assertEqual(
            [op.seq for op in self.sess.storage.ops_for_request(0)],
            [7, 8, 9, 10, 11, 12],
        )

    def test_trace_is_per_request_isolated(self):
        r0 = self.sess.read(0)
        r1 = self.sess.read(1)
        self.assertEqual(len(r0.ops), 6)
        self.assertEqual(len(r1.ops), 6)
        # request ids label the two requests inside the storage log.
        self.assertEqual({op.request_id for op in r0.ops}, {0})
        self.assertEqual({op.request_id for op in r1.ops}, {1})
        # Sequences are globally numbered without gaps.
        all_seqs = [op.seq for op in self.sess.storage.events]
        self.assertEqual(all_seqs, list(range(len(all_seqs))))


if __name__ == "__main__":
    unittest.main()
