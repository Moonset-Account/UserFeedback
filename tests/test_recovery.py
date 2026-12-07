"""恢复场景：从已认证 XOR 等式中唯一确定块、欠定不猜测、块级校验。"""

from _helpers import SecurecastTestCase
from securecast import Manifest, Receiver
from securecast.crypto import xor_blocks
from securecast.samples import make_data_frame, make_xor_frame


class XorRecoveryTest(SecurecastTestCase):
    def test_recover_missing_block_from_xor_equation(self):
        session = self.session
        # DATA 帧只交付块 1、2；块 0 通过 XOR(0,1,2) 恢复。
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(self.frame_by_seq(2))
        self.assertIsNone(self.receiver.get_block(0))

        xor_seq = session.xor_seqs[0]  # XOR(0,1,2)
        result = self.receiver.ingest_frame(self.frame_by_seq(xor_seq))
        self.assertTrue(result.accepted)

        recovered = self.receiver.get_block(0)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.data, session.blocks[0])
        # 依赖集合应包含三个帧序号。
        self.assertEqual(
            recovered.dependencies, frozenset({1, 2, xor_seq})
        )
        # 恢复块同样只释放一次。
        drained = self.receiver.drain_new()
        self.assertEqual([b.index for b in drained], [0, 1, 2])
        self.assertEqual(self.receiver.drain_new(), ())

    def test_underdetermined_system_publishes_nothing_guessed(self):
        session = self.session
        # 只有 XOR(4,5)：两个自由变量，任何一个都不能唯一确定。
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[2])
        )
        self.assertIsNone(self.receiver.get_block(4))
        self.assertIsNone(self.receiver.get_block(5))
        # 补入块 4 的 DATA 帧后，块 5 才能唯一确定。
        self.receiver.ingest_frame(self.frame_by_seq(4))
        self.assertEqual(
            self.receiver.get_block(5).data, session.blocks[5]
        )

    def test_out_of_order_delivery_converges(self):
        # 逆序喂入全部帧，结果与顺序交付一致。
        for frame in reversed(self.session.frames):
            result = self.receiver.ingest_frame(frame)
            self.assertTrue(result.accepted, result.detail)
        drained = self.receiver.drain_new()
        self.assertEqual(
            [b.data for b in drained], list(self.session.blocks)
        )

    def test_interleaved_lines_and_partial_progress(self):
        frames = self.session.frames
        # 交错喂入：先 XOR，再部分 DATA，观察逐步可解。
        xor_012 = self.frame_by_seq(self.session.xor_seqs[0])
        self.receiver.ingest_frame(xor_012)
        self.assertEqual(self.receiver.published_blocks(), ())

        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(self.frame_by_seq(1))
        # 此时 b2 = xor ^ b0 ^ b1 应可唯一确定并通过块级校验。
        block2 = self.receiver.get_block(2)
        self.assertIsNotNone(block2)
        self.assertEqual(block2.data, self.session.blocks[2])

        # 继续把剩余帧交错喂完。
        for frame in frames:
            if frame.seq not in {0, 1, xor_012.seq}:
                self.receiver.ingest_frame(frame)
        self.assertEqual(len(self.receiver.published_blocks()), 6)

    def test_duplicate_identical_frame_is_idempotent(self):
        frame = self.frame_by_seq(0)
        first = self.receiver.ingest_frame(frame)
        second = self.receiver.ingest_frame(frame)
        third = self.receiver.ingest_frame(frame)
        self.assertEqual(first.status, "accepted")
        self.assertEqual(second.status, "duplicate")
        self.assertEqual(third.status, "duplicate")
        self.assertEqual(len(self.receiver.drain_new()), 1)
        self.assertEqual(self.receiver.stats()["frames_authenticated"], 1)

    def test_recovered_block_must_pass_block_hmac(self):
        session = self.session
        # 构造一个清单 HMAC 错误的会话：块 0 的期望值被替换。
        bad_hmacs = list(session.manifest.block_hmacs)
        bad_hmacs[0] = bytes(32)
        manifest = Manifest(
            session.manifest.block_count,
            session.manifest.block_size,
            tuple(bad_hmacs),
        )
        receiver = Receiver(manifest, session.frame_key, session.block_key)

        # 用 b1、b2 与 XOR(0,1,2) 唯一推导 b0，但块级校验必然失败。
        receiver.ingest_frame(self.frame_by_seq(1))
        receiver.ingest_frame(self.frame_by_seq(2))
        receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[0])
        )
        self.assertIsNone(receiver.get_block(0))
        self.assertIn(0, receiver.block_hmac_failures)
        # 其余两块正常发布。
        self.assertEqual(
            sorted(b.index for b in receiver.drain_new()), [1, 2]
        )

    def test_data_frame_directly_uniquely_determines_block(self):
        session = self.session
        self.receiver.ingest_frame(self.frame_by_seq(3))
        block = self.receiver.get_block(3)
        self.assertEqual(block.data, session.blocks[3])
        self.assertEqual(block.dependencies, frozenset({3}))
