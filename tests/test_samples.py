"""样本生成器与端到端可复现性测试。"""

from _helpers import SecurecastTestCase
from securecast import Receiver, build_sample_session
from securecast.crypto import xor_blocks
from securecast.samples import (
    DEFAULT_KEY_SEED,
    derive_test_keys,
    make_xor_frame,
)


class SampleBuilderTest(SecurecastTestCase):
    def test_session_is_deterministic(self):
        left = build_sample_session()
        right = build_sample_session()
        self.assertEqual(left.frame_key, right.frame_key)
        self.assertEqual(left.block_key, right.block_key)
        self.assertEqual(left.blocks, right.blocks)
        self.assertEqual(
            [f.tag for f in left.frames], [f.tag for f in right.frames]
        )

    def test_derived_keys_are_distinct(self):
        frame_key, block_key = derive_test_keys()
        self.assertEqual(len(frame_key), 32)
        self.assertEqual(len(block_key), 32)
        self.assertNotEqual(frame_key, block_key)
        self.assertEqual(
            derive_test_keys(DEFAULT_KEY_SEED), (frame_key, block_key)
        )

    def test_xor_frame_payload_matches_block_xor(self):
        session = self.session
        xor_frame = next(
            f for f in session.frames if f.seq == session.xor_seqs[0]
        )
        expected = xor_blocks(
            [session.blocks[i] for i in xor_frame.indices]
        )
        self.assertEqual(xor_frame.payload, expected)

    def test_custom_xor_group_session(self):
        session = build_sample_session(
            block_count=4,
            block_size=8,
            xor_groups=((0, 1), (1, 2), (2, 3)),
            data_seed=42,
        )
        receiver = Receiver(
            session.manifest, session.frame_key, session.block_key
        )
        for frame in session.frames:
            result = receiver.ingest_frame(frame)
            self.assertTrue(result.accepted, result.detail)
        self.assertEqual(
            [b.data for b in receiver.drain_new()],
            list(session.blocks),
        )

    def test_end_to_end_shuffled_delivery_matches_manifest(self):
        import random

        session = build_sample_session(data_seed=7)
        receiver = Receiver(
            session.manifest, session.frame_key, session.block_key
        )
        shuffled = list(session.frames)
        random.Random(99).shuffle(shuffled)
        # 每个合法帧重复投递一次，验证幂等。
        for frame in shuffled:
            receiver.ingest_frame(frame)
            receiver.ingest_frame(frame)

        published = {b.index: b for b in receiver.published_blocks()}
        self.assertEqual(set(published), set(range(session.manifest.block_count)))
        for index, block in enumerate(session.blocks):
            self.assertEqual(published[index].data, block)
            self.assertFalse(published[index].tainted)
        self.assertEqual(receiver.stats()["frames_authenticated"], 9)

    def test_rebuild_after_conflict_recovers_independent_subsystem(self):
        # 冲突后独立子系统（b4/b5 + XOR(4,5)）完整可用。
        session = self.session
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(0))
        )
        self.receiver.ingest_frame(self.frame_by_seq(4))
        xor_45 = self.frame_by_seq(session.xor_seqs[2])
        self.receiver.ingest_frame(xor_45)
        self.assertEqual(
            self.receiver.get_block(5).data, session.blocks[5]
        )
        self.assertFalse(self.receiver.get_block(5).tainted)
        self.assertFalse(self.receiver.get_block(4).tainted)
        # 冲突子系统中的块 0 保持污染标记。
        self.assertTrue(self.receiver.get_block(0).tainted)
