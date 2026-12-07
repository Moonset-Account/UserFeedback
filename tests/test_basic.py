"""正常场景：帧认证、全量交付、块级校验与规范编码。"""

from _helpers import SecurecastTestCase
from securecast import (
    FRAME_TYPE_DATA,
    canonical_frame_bytes,
    compute_block_hmac,
    compute_frame_tag,
    verify_block_hmac,
    verify_frame_tag,
)


class CryptoPrimitivesTest(SecurecastTestCase):
    def test_frame_tag_roundtrip(self):
        frame = self.frame_by_seq(0)
        self.assertTrue(
            verify_frame_tag(
                self.session.frame_key,
                frame.frame_type,
                frame.seq,
                frame.indices,
                frame.payload,
                frame.tag,
            )
        )

    def test_wrong_key_rejected(self):
        frame = self.frame_by_seq(0)
        wrong_key = bytes(32)
        self.assertFalse(
            verify_frame_tag(
                wrong_key,
                frame.frame_type,
                frame.seq,
                frame.indices,
                frame.payload,
                frame.tag,
            )
        )

    def test_canonical_encoding_is_deterministic_and_domains_separated(self):
        frame = self.frame_by_seq(0)
        encoded = canonical_frame_bytes(
            frame.frame_type, frame.seq, frame.indices, frame.payload
        )
        # 确定性：同样输入编码一致。
        self.assertEqual(
            encoded,
            canonical_frame_bytes(
                frame.frame_type, frame.seq, frame.indices, frame.payload
            ),
        )
        # 域分隔：帧标签与块 HMAC 即使输入字节相同也不相等。
        self.assertNotEqual(
            compute_frame_tag(
                self.session.frame_key,
                frame.frame_type,
                frame.seq,
                frame.indices,
                frame.payload,
            ),
            compute_block_hmac(self.session.frame_key, frame.payload),
        )

    def test_block_hmac_manifest_match(self):
        for index, block in enumerate(self.session.blocks):
            self.assertTrue(
                verify_block_hmac(
                    self.session.block_key,
                    block,
                    self.session.manifest.block_hmacs[index],
                )
            )

    def test_canonical_encoding_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            canonical_frame_bytes(99, 0, (0,), b"x")
        with self.assertRaises(ValueError):
            canonical_frame_bytes(FRAME_TYPE_DATA, -1, (0,), b"x")
        with self.assertRaises(ValueError):
            canonical_frame_bytes(FRAME_TYPE_DATA, 0, (), b"x")


class HappyPathTest(SecurecastTestCase):
    def test_all_data_frames_publish_all_blocks(self):
        for seq in self.session.data_seqs:
            result = self.receiver.ingest_frame(self.frame_by_seq(seq))
            self.assertTrue(result.accepted)
            self.assertEqual(result.status, "accepted")

        published = self.receiver.published_blocks()
        self.assertEqual(len(published), len(self.session.blocks))
        for index, block in enumerate(self.session.blocks):
            self.assertEqual(self.receiver.get_block(index).data, block)
            self.assertFalse(self.receiver.get_block(index).tainted)

    def test_drain_releases_each_block_once_and_in_order(self):
        self.ingest_all()
        first = self.receiver.drain_new()
        self.assertEqual([b.index for b in first], list(range(6)))
        # 再次取走为空：块不会被二次释放。
        self.assertEqual(self.receiver.drain_new(), ())

    def test_xor_frames_are_independent_equations(self):
        # 仅 XOR 帧、没有 DATA 帧时，任何块都无法唯一确定。
        for seq in self.session.xor_seqs:
            result = self.receiver.ingest_frame(self.frame_by_seq(seq))
            self.assertTrue(result.accepted)
        self.assertEqual(self.receiver.published_blocks(), ())
        self.assertEqual(self.receiver.drain_new(), ())

    def test_stats_reflect_processing(self):
        self.ingest_all()
        self.receiver.drain_new()  # 阅读端取走后待读队列清零
        stats = self.receiver.stats()
        self.assertEqual(stats["frames_authenticated"], 9)
        self.assertEqual(stats["active_equations"], 9)
        self.assertEqual(stats["published"], 6)
        self.assertEqual(stats["pending"], 0)
        self.assertEqual(stats["conflicts"], 0)
        self.assertEqual(stats["rejected_frames"], 0)
