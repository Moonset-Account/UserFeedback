"""编码层测试：域分离、字段边界、规范化确定性。"""

import unittest

from merkle_range.encoding import (
    TAG_LEAF,
    TAG_NODE,
    ByteReader,
    canonical_payload,
    digest,
    frame,
    tagged,
    u32,
    u64,
)
from merkle_range.keys import CompositeKey
from merkle_range.tree import leaf_commit_digest, _make_internal
from merkle_range import Row


class EncodingTests(unittest.TestCase):
    def test_integer_encoding_is_big_endian_fixed_width(self):
        self.assertEqual(u32(1), b"\x00\x00\x00\x01")
        self.assertEqual(u64(1), b"\x00" * 7 + b"\x01")
        with self.assertRaises(ValueError):
            u32(2**32)
        with self.assertRaises(ValueError):
            u64(-1)

    def test_frame_prevents_field_boundary_confusion(self):
        # 不同长度的键直接拼接会碰撞；长度帧让它们可区分。
        a = frame(b"ab") + frame(b"c")
        b = frame(b"a") + frame(b"bc")
        self.assertNotEqual(a, b)
        reader = ByteReader(a)
        self.assertEqual(reader.read_frame(), b"ab")
        self.assertEqual(reader.read_frame(), b"c")
        self.assertTrue(reader.at_end())

    def test_truncated_wire_is_rejected(self):
        reader = ByteReader(frame(b"abc"))
        with self.assertRaises(ValueError):
            ByteReader(b"\x00\x00\x00\x05ab").read_frame()

    def test_canonical_payload_is_order_independent(self):
        d1 = canonical_payload({"a": 1, "b": [1, 2, {"x": "y"}]})
        d2 = canonical_payload({"b": [1, 2, {"x": "y"}], "a": 1})
        self.assertEqual(d1, d2)

    def test_canonical_payload_distinguishes_types(self):
        self.assertNotEqual(canonical_payload(1), canonical_payload("1"))
        self.assertNotEqual(canonical_payload(True), canonical_payload(1))
        self.assertNotEqual(canonical_payload(None), canonical_payload(0))

    def test_domain_tags_separate_leaf_and_node(self):
        self.assertNotEqual(TAG_LEAF, TAG_NODE)
        preimage_leaf = tagged(b"k", b"d", tag=TAG_LEAF)
        preimage_node = tagged(b"k", b"d", tag=TAG_NODE)
        self.assertNotEqual(digest(preimage_leaf), digest(preimage_node))

    def test_leaf_digest_changes_with_payload_or_key(self):
        base = Row("k", 1, {"v": 1})
        changed_payload = Row("k", 1, {"v": 2})
        changed_key = Row("k", 2, {"v": 1})
        d0 = leaf_commit_digest(base)
        self.assertNotEqual(d0, leaf_commit_digest(changed_payload))
        self.assertNotEqual(d0, leaf_commit_digest(changed_key))

    def test_composite_key_ordering_and_self_delimiting_encode(self):
        k1 = CompositeKey("a", 5)
        k2 = CompositeKey("a", 6)
        k3 = CompositeKey("b", 1)
        self.assertTrue(k1 < k2 < k3)
        # 编码可无损往返。
        reader = ByteReader(k1.encode() + k3.encode())
        self.assertEqual(CompositeKey.decode(reader), k1)
        self.assertEqual(CompositeKey.decode(reader), k3)
        self.assertTrue(reader.at_end())

    def test_same_business_key_distinguished_by_row_number(self):
        rows = [CompositeKey("dup", i) for i in range(3)]
        self.assertEqual(len({k.encode() for k in rows}), 3)

    def test_internal_node_needs_distinct_children(self):
        from merkle_range.tree import LeafNode

        leaf_a = LeafNode(
            key=CompositeKey("a", 1),
            payload={"v": 1},
            leaf_digest=b"\x11" * 32,
            node_digest=b"\xaa" * 32,
        )
        leaf_b = LeafNode(
            key=CompositeKey("b", 1),
            payload={"v": 2},
            leaf_digest=b"\x22" * 32,
            node_digest=b"\xbb" * 32,
        )
        node = _make_internal(leaf_a, leaf_b)
        self.assertEqual(node.leaf_count, 2)
        self.assertEqual(node.child_digests, (b"\xaa" * 32, b"\xbb" * 32))
        # 交换子节点顺序会改变摘要。
        from merkle_range.encoding import TAG_NODE

        swapped_preimage = tagged(
            leaf_b.min_key.encode(),
            leaf_a.max_key.encode(),
            u64(2),
            frame(b"\xbb" * 32) + frame(b"\xaa" * 32),
            tag=TAG_NODE,
        )
        self.assertNotEqual(digest(swapped_preimage), node.node_digest)


if __name__ == "__main__":
    unittest.main()
