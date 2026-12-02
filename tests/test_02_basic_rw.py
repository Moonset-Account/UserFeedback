"""Normal scenarios: initial batch, read/write round trips, result shape."""

import unittest

from replay_oram import FILLER_BID, ReplayORAM, make_payload, path_addresses


def make_session(**overrides):
    params = dict(
        depth=2,
        bucket_capacity=2,
        block_size=16,
        tape=[(i * 5 + 1) % 4 for i in range(64)],
        initial_blocks={i: make_payload(i, 16) for i in range(6)},
        stash_capacity=16,
    )
    params.update(overrides)
    return ReplayORAM(**params)


class TestNormalReadWrite(unittest.TestCase):
    def test_initial_position_map_and_invariants(self):
        sess = make_session()
        # Bulk loader assigns leaf = bid % num_leaves.
        self.assertEqual(sess.position, {i: i % 4 for i in range(6)})
        sess.assert_invariants()

        # Exact initial slot image (deepest-fit placement, bid sorting).
        ids = lambda addr: [b.bid for b in sess.storage.buckets[addr]]  # noqa: E731
        self.assertEqual(ids(3), [0, 4])   # leaf 0 bucket
        self.assertEqual(ids(4), [1, 5])   # leaf 1 bucket
        self.assertEqual(ids(5), [2, FILLER_BID])
        self.assertEqual(ids(6), [3, FILLER_BID])
        for addr in (0, 1, 2):
            self.assertEqual(ids(addr), [FILLER_BID, FILLER_BID])

    def test_read_every_initial_block_returns_synthetic_payload(self):
        sess = make_session()
        for bid in range(6):
            result = sess.read(bid)
            self.assertTrue(result.found)
            self.assertEqual(result.data, make_payload(bid, 16))
            sess.assert_invariants()

    def test_write_then_read_returns_updated_data_and_keeps_others(self):
        sess = make_session()
        new_data = bytes((i * 3 + 1) & 0xFF for i in range(16))
        result = sess.write(2, new_data)
        self.assertTrue(result.found)
        self.assertEqual(result.data, new_data)
        again = sess.read(2)
        self.assertEqual(again.data, new_data)
        # Other blocks untouched.
        for bid in (0, 1, 3, 4, 5):
            self.assertEqual(sess.read(bid).data, make_payload(bid, 16))
        sess.assert_invariants()

    def test_request_result_carries_client_and_storage_views(self):
        sess = make_session()
        result = sess.read(3)
        ans = result.answer
        self.assertEqual(ans.request_id, 0)
        self.assertEqual(ans.op, "read")
        self.assertEqual(ans.bid, 3)
        self.assertTrue(ans.found)
        self.assertFalse(ans.decoy)
        self.assertEqual(ans.path_leaf, 3)  # position[3] == 3
        self.assertEqual(ans.tape_leaves, (sess.tape.leaves[0],))
        # One tape symbol consumed for the reassignment.
        self.assertEqual(sess.tape.cursor, 1)
        # Storage view: D+1 reads root->leaf then D+1 writes leaf->root.
        self.assertEqual(len(result.ops), 6)
        self.assertEqual([op.phase for op in result.ops],
                         ["read", "read", "read", "write", "write", "write"])
        self.assertEqual(result.sequence,
                         (("R", 0), ("R", 2), ("R", 6),
                          ("W", 6), ("W", 2), ("W", 0)))
        # Every bucket slot is a fixed-length block.
        for slots in sess.storage.buckets:
            self.assertEqual(len(slots), 2)
            for block in slots:
                self.assertEqual(len(block.data), 16)

    def test_each_request_trace_matches_path_and_ordering(self):
        sess = make_session()
        for bid in range(6):
            before_cursor = sess.tape.cursor
            result = sess.read(bid)
            D = 2
            read_addrs = [op.address for op in result.ops if op.phase == "read"]
            write_addrs = [op.address for op in result.ops if op.phase == "write"]
            self.assertEqual(
                read_addrs, path_addresses(result.answer.path_leaf, D)
            )
            self.assertEqual(write_addrs, list(reversed(read_addrs)))
            for op in result.ops:
                self.assertEqual(len(op.block_ids), sess.bucket_capacity)
                self.assertEqual(op.depth, (op.address + 1).bit_length() - 1)
            # Exactly one tape symbol per known-block request.
            self.assertEqual(sess.tape.cursor, before_cursor + 1)
            sess.assert_invariants()

    def test_write_request_has_same_trace_shape(self):
        sess = make_session()
        result = sess.write(0, b"Z" * 16)
        self.assertEqual([m for m, _ in result.sequence],
                         ["R", "R", "R", "W", "W", "W"])
        self.assertEqual(result.data, b"Z" * 16)
        self.assertEqual(sess.read(0).data, b"Z" * 16)

    def test_wrong_payload_length_rejected(self):
        sess = make_session()
        with self.assertRaises(ValueError):
            sess.write(0, b"too-short")
        # Failed validation happens before any state change.
        self.assertEqual(sess.tape.cursor, 0)
        self.assertEqual(sess.position[0], 0)


if __name__ == "__main__":
    unittest.main()
