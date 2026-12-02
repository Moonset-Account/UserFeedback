"""Tests for deterministic primitives: payloads, addresses, tape, storage."""

import unittest

from replay_oram import (
    FILLER_BID,
    Block,
    BucketStorage,
    RandomTape,
    TapeExhaustedError,
    bucket_address,
    depth_of_address,
    make_payload,
    path_addresses,
)


class TestPayloadAndAddresses(unittest.TestCase):
    def test_make_payload_is_fixed_length_and_deterministic(self):
        for size in (1, 7, 16, 64):
            p1 = make_payload(3, size)
            p2 = make_payload(3, size)
            self.assertEqual(len(p1), size)
            self.assertEqual(p1, p2)
        self.assertNotEqual(make_payload(1, 16), make_payload(2, 16))

    def test_heap_address_formula_d2(self):
        # Depth 2 tree: root=0; depth-1 nodes 1,2; leaves 3..6.
        self.assertEqual(bucket_address(2, 0, 0), 0)
        self.assertEqual(bucket_address(2, 0, 1), 1)
        self.assertEqual(bucket_address(2, 1, 1), 1)
        self.assertEqual(bucket_address(2, 2, 1), 2)
        self.assertEqual(bucket_address(2, 3, 1), 2)
        self.assertEqual(bucket_address(2, 0, 2), 3)
        self.assertEqual(bucket_address(2, 1, 2), 4)
        self.assertEqual(bucket_address(2, 2, 2), 5)
        self.assertEqual(bucket_address(2, 3, 2), 6)

    def test_path_addresses_root_to_leaf(self):
        self.assertEqual(path_addresses(3, 2), [0, 2, 6])
        self.assertEqual(path_addresses(0, 3), [0, 1, 3, 7])
        self.assertEqual(path_addresses(7, 3), [0, 2, 6, 14])
        # Every consecutive pair is a valid heap parent/child edge.
        for leaf in range(1 << 3):
            path = path_addresses(leaf, 3)
            for parent, child in zip(path, path[1:]):
                self.assertIn(child, (2 * parent + 1, 2 * parent + 2))

    def test_depth_of_address_inverse(self):
        for addr in range(15):
            self.assertEqual(depth_of_address(addr), (addr + 1).bit_length() - 1)
        # Round-trip with the address builder for every leaf path node.
        for leaf in range(8):
            for depth, addr in enumerate(path_addresses(leaf, 3)):
                self.assertEqual(depth_of_address(addr), depth)

    def test_address_validation(self):
        with self.assertRaises(ValueError):
            bucket_address(2, 4, 0)   # leaf out of range
        with self.assertRaises(ValueError):
            bucket_address(2, 0, 3)   # depth beyond total
        with self.assertRaises(TypeError):
            bucket_address(2, "0", 0)  # type: ignore[arg-type]


class TestRandomTape(unittest.TestCase):
    def test_consume_in_order_and_cursor(self):
        tape = RandomTape([0, 1, 2])
        self.assertEqual(tape.length, 3)
        self.assertEqual(tape.remaining, 3)
        self.assertEqual(tape.next_leaf(4), 0)
        self.assertEqual(tape.cursor, 1)
        self.assertEqual(tape.next_leaf(4), 1)
        self.assertEqual(tape.remaining, 1)
        self.assertEqual(tape.snapshot_cursor(), 2)
        tape.restore_cursor(0)
        self.assertEqual(tape.cursor, 0)
        self.assertEqual(tape.next_leaf(4), 0)

    def test_exhaustion(self):
        tape = RandomTape([0])
        tape.next_leaf(2)
        with self.assertRaises(TapeExhaustedError) as ctx:
            tape.next_leaf(2)
        self.assertEqual(ctx.exception.cursor, 1)
        self.assertEqual(ctx.exception.length, 1)

    def test_leaf_range_validated_at_consumption(self):
        tape = RandomTape([5])
        with self.assertRaises(ValueError):
            tape.next_leaf(4)

    def test_construction_rejects_bad_values(self):
        with self.assertRaises(TypeError):
            RandomTape([0, True])  # bool is not a valid leaf marker
        with self.assertRaises(ValueError):
            RandomTape([-1])
        with self.assertRaises(TypeError):
            RandomTape(b"\x00\x01")


class TestBucketStorage(unittest.TestCase):
    def test_new_storage_is_all_equal_length_filler(self):
        store = BucketStorage(depth=2, bucket_capacity=2, block_size=8)
        self.assertEqual(store.num_buckets, 7)
        self.assertEqual(store.num_leaves, 4)
        for addr, slots in enumerate(store.buckets):
            self.assertEqual(len(slots), 2)
            for block in slots:
                self.assertIsInstance(block, Block)
                self.assertEqual(block.bid, FILLER_BID)
                self.assertEqual(len(block.data), 8)
                self.assertEqual(block.data, bytes([0xA7]) * 8)
            # Shared filler instance is fine (blocks are immutable).
            self.assertIs(slots[0], store.filler)

    def test_read_and_write_record_events_with_addresses(self):
        store = BucketStorage(depth=1, bucket_capacity=2, block_size=4)
        op, slots = store.read_bucket(0, request_id=0, depth=0)
        self.assertEqual(op.phase, "read")
        self.assertEqual(op.address, 0)
        self.assertEqual(op.depth, 0)
        self.assertEqual(op.block_ids, (FILLER_BID, FILLER_BID))
        self.assertEqual(op.seq, 0)

        real = Block(7, make_payload(7, 4))
        op2 = store.write_bucket(
            1, [real, store.filler], request_id=0, depth=1, phase="write"
        )
        self.assertEqual(op2.seq, 1)
        self.assertEqual(op2.block_ids, (7, FILLER_BID))
        self.assertEqual(store.buckets[1][0].bid, 7)
        self.assertEqual(store.compact_sequence(), [("R", 0), ("W", 1)])
        self.assertEqual([e.seq for e in store.ops_for_request(0)], [0, 1])

    def test_write_requires_exact_capacity_and_length(self):
        store = BucketStorage(depth=1, bucket_capacity=2, block_size=4)
        with self.assertRaises(ValueError):
            store.write_bucket(0, [store.filler], request_id=0)
        with self.assertRaises(ValueError):
            store.write_bucket(
                0, [Block(1, b"short"), store.filler], request_id=0
            )
        with self.assertRaises(IndexError):
            store.read_bucket(99, request_id=0)

    def test_bad_constructor_arguments(self):
        with self.assertRaises(ValueError):
            BucketStorage(depth=-1)
        with self.assertRaises(ValueError):
            BucketStorage(bucket_capacity=0)
        with self.assertRaises(ValueError):
            BucketStorage(block_size=0)


if __name__ == "__main__":
    unittest.main()
