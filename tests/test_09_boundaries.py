"""Boundary configurations and error/rollback edge cases."""

import unittest

from replay_oram import (
    FILLER_BID,
    ReplayORAM,
    ReplayORAMError,
    StashCapacityError,
    TapeExhaustedError,
    make_payload,
)


class TestTreeGeometryBoundaries(unittest.TestCase):
    def test_depth_zero_single_bucket_root_is_leaf(self):
        sess = ReplayORAM(
            depth=0, bucket_capacity=2, block_size=8,
            tape=[0, 0, 0],
            initial_blocks={0: make_payload(0, 8), 1: make_payload(1, 8)},
            stash_capacity=8,
        )
        self.assertEqual(sess.num_leaves, 1)
        self.assertEqual(sess.storage.num_buckets, 1)
        self.assertEqual([b.bid for b in sess.storage.buckets[0]], [0, 1])

        result = sess.read(0)
        self.assertEqual(result.answer.path_leaf, 0)
        self.assertEqual(result.sequence, (("R", 0), ("W", 0)))
        self.assertTrue(result.found)
        self.assertEqual(result.data, make_payload(0, 8))
        # The only leaf is 0, so the tape leaf must validate as 0.
        self.assertEqual(result.answer.tape_leaves, (0,))
        sess.assert_invariants()

    def test_single_slot_buckets(self):
        sess = ReplayORAM(
            depth=2, bucket_capacity=1, block_size=8,
            tape=[i % 4 for i in range(32)],
            initial_blocks={i: make_payload(i, 8) for i in range(4)},
            stash_capacity=8,
        )
        # Four leaves, one block each in the leaf buckets.
        for leaf in range(4):
            addr = 3 + leaf
            self.assertEqual([b.bid for b in sess.storage.buckets[addr]], [leaf])
        for bid in range(4):
            r = sess.read(bid)
            self.assertEqual(len(r.ops), 6)
            for op in r.ops:
                self.assertEqual(len(op.block_ids), 1)
            self.assertEqual(r.data, make_payload(bid, 8))
            sess.assert_invariants()

    def test_empty_initial_batch_all_filler(self):
        # An explicit empty batch still emits provisioning writes for every
        # bucket, all filled with equal-length padding.
        sess = ReplayORAM(depth=2, bucket_capacity=2, block_size=8,
                          tape=[0], initial_blocks={})
        for slots in sess.storage.buckets:
            self.assertTrue(all(b.bid == FILLER_BID for b in slots))
        self.assertEqual(len(sess.storage.events), 7)  # init provisioning
        r = sess.read(123)
        self.assertFalse(r.found)
        self.assertTrue(all(
            op.block_ids == (FILLER_BID, FILLER_BID) for op in r.ops
        ))


class TestValidationAndAtomicity(unittest.TestCase):
    def test_negative_and_non_int_block_numbers(self):
        sess = ReplayORAM()
        with self.assertRaises(ValueError):
            sess.read(-1)
        with self.assertRaises(TypeError):
            sess.read("7")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            sess.read(True)  # bool is not a block number

    def test_write_requires_bytes_and_fixed_length(self):
        sess = ReplayORAM(depth=1, bucket_capacity=2, block_size=4,
                          initial_blocks={0: b"\x00\x00\x00\x00"})
        with self.assertRaises(TypeError):
            sess.write(0, "not-bytes")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            sess.write(0, b"123")
        with self.assertRaises(ValueError):
            sess.write(0, b"12345")

    def test_bad_geometry_and_capacity(self):
        with self.assertRaises(ValueError):
            ReplayORAM(depth=-1)
        with self.assertRaises(ValueError):
            ReplayORAM(bucket_capacity=0)
        with self.assertRaises(ValueError):
            ReplayORAM(stash_capacity=-1)

    def test_initial_batch_exceeds_tree_capacity(self):
        # D=1, K=1 -> 3 buckets * 1 slot = 3 blocks max.
        with self.assertRaises(ReplayORAMError):
            ReplayORAM(
                depth=1, bucket_capacity=1, block_size=8,
                initial_blocks={i: make_payload(i, 8) for i in range(4)},
            )

    def test_tape_leaf_out_of_range_rolls_back(self):
        sess = ReplayORAM(
            depth=1, bucket_capacity=1, block_size=8,
            tape=[9],  # only leaf 0,1 exist
            initial_blocks={0: make_payload(0, 8)},
        )
        fp = sess.fingerprint()
        with self.assertRaises(ValueError):
            sess.read(0)
        self.assertEqual(sess.fingerprint(), fp)
        self.assertEqual(sess.tape.cursor, 0)

    def test_tape_exhaustion_rolls_back(self):
        sess = ReplayORAM(
            depth=1, bucket_capacity=1, block_size=8,
            tape=[],  # no reassignment leaf for the known block
            initial_blocks={0: make_payload(0, 8)},
        )
        fp = sess.fingerprint()
        with self.assertRaises(TapeExhaustedError):
            sess.read(0)
        self.assertEqual(sess.fingerprint(), fp)
        self.assertEqual(sess.tape.cursor, 0)
        # The storage side still recorded the path reads before failure.
        read_ops = [op for op in sess.storage.events if op.phase == "read"]
        self.assertEqual(len(read_ops), 2)

    def test_overflow_is_a_known_error_type(self):
        # Minimal trigger: D=0 cannot strand; use the derived D=1/C=0 case.
        sess = ReplayORAM(
            depth=1, bucket_capacity=1, block_size=8, tape=[0] * 8,
            initial_blocks={0: make_payload(0, 8),
                            1: make_payload(1, 8),
                            2: make_payload(2, 8)},
            stash_capacity=0,
        )
        sess.read(0)
        with self.assertRaises(StashCapacityError):
            sess.read(1)

    def test_all_slots_always_equal_length_after_mixed_ops(self):
        sess = ReplayORAM(
            depth=2, bucket_capacity=3, block_size=11,
            tape=[(i * 3) % 4 for i in range(40)],
            initial_blocks={i: make_payload(i, 11) for i in range(10)},
            stash_capacity=20,
        )
        for i in range(20):
            if i % 4 == 0:
                sess.write(i % 10, make_payload(i, 11))
            else:
                sess.read(i % 10)
        for slots in sess.storage.buckets:
            for block in slots:
                self.assertEqual(len(block.data), 11)
                if block.bid == FILLER_BID:
                    self.assertEqual(block.data, bytes([0xA7]) * 11)
        sess.assert_invariants()


if __name__ == "__main__":
    unittest.main()
