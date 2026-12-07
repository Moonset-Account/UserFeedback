"""额外边界与交错场景测试。"""

from _helpers import SecurecastTestCase
from securecast import (
    FRAME_TYPE_XOR,
    Frame,
    TaintReason,
    compute_frame_tag,
)


class EdgeCasesTest(SecurecastTestCase):
    def test_block_published_before_and_after_unrelated_frames(self):
        # 先发 b0，再发 XOR(4,5) 与 b4 的 DATA 帧：b5 随之被唯一恢复，
        # 三者按块序号有序释放且各只释放一次。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(
            self.frame_by_seq(self.session.xor_seqs[2])
        )
        self.receiver.ingest_frame(self.frame_by_seq(4))
        first = self.receiver.drain_new()
        self.assertEqual([b.index for b in first], [0, 4, 5])
        self.receiver.ingest_frame(self.frame_by_seq(1))
        second = self.receiver.drain_new()
        self.assertEqual([b.index for b in second], [1])
        self.assertEqual(self.receiver.drain_new(), ())

    def test_multiple_conflicts_accumulate_independently(self):
        session = self.session
        # 完整发布后，在帧 0 与帧 4 上分别制造冲突。
        self.ingest_all()
        self.receiver.drain_new()

        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(0))
        )
        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(4))
        )

        self.assertEqual(len(self.receiver.conflicts), 2)
        self.assertEqual(
            set(self.receiver.conflicted_sequences), {0, 4}
        )
        # 污染判定依据 RREF 最简主元行的认证依据：
        # b0、b4 的取值直接来自冲突 DATA 帧；b2、b5 有独立的 DATA
        # 主元帧支撑（XOR 等式在全 DATA 在场时为冗余等式），保持干净。
        tainted = {
            b.index for b in self.receiver.published_blocks() if b.tainted
        }
        self.assertEqual(tainted, {0, 4})
        clean = {
            b.index
            for b in self.receiver.published_blocks()
            if not b.tainted
        }
        self.assertEqual(clean, {1, 2, 3, 5})

    def test_conflict_on_xor_basis_taints_recovered_block_only(self):
        # 当 XOR 帧确实是某块的 RREF 主元依据时，污染精确命中该块。
        session = self.session
        # 不提供 b2 的 DATA 帧：b2 只能由 XOR(0,1,2) 推出。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[0])
        )
        self.receiver.drain_new()
        b2_deps = self.receiver.get_block(2).dependencies
        self.assertIn(session.xor_seqs[0], b2_deps)

        self.receiver.ingest_frame(
            self.make_alt_version(
                self.frame_by_seq(session.xor_seqs[0])
            )
        )
        self.assertTrue(self.receiver.get_block(2).tainted)
        self.assertFalse(self.receiver.get_block(0).tainted)
        self.assertFalse(self.receiver.get_block(1).tainted)

    def test_conflict_on_one_line_does_not_block_other_line(self):
        session = self.session
        # 线路 0 的 DATA 帧 0 冲突；线路 1 的 XOR(4,5) 仍可正常工作。
        self.receiver.ingest_frame(self.frame_by_seq(4))
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(0))
        )
        result = self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[2])
        )
        self.assertTrue(result.accepted)
        b5 = self.receiver.get_block(5)
        self.assertIsNotNone(b5)
        self.assertFalse(b5.tainted)

    def test_duplicate_then_conflict_sequence(self):
        frame = self.frame_by_seq(0)
        self.receiver.ingest_frame(frame)
        # 完全相同的重复帧：幂等。
        dup = self.receiver.ingest_frame(frame)
        self.assertEqual(dup.status, "duplicate")
        # 随后同序号不同版本：升级为冲突。
        conflict = self.receiver.ingest_frame(self.make_alt_version(frame))
        self.assertEqual(conflict.status, "equivocation")
        self.assertEqual(len(self.receiver.conflicts), 1)
        self.assertTrue(self.receiver.get_block(0).tainted)

    def test_rref_dependency_set_is_symmetric_difference(self):
        session = self.session
        # b1、b2 + XOR(0,1,2) 恢复 b0，依赖应为三个帧序号的对称差集合。
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(self.frame_by_seq(2))
        xor_seq = session.xor_seqs[0]
        self.receiver.ingest_frame(self.frame_by_seq(xor_seq))
        b0 = self.receiver.get_block(0)
        self.assertEqual(b0.dependencies, frozenset({1, 2, xor_seq}))
        # 直接 DATA 帧的依赖只有自身。
        self.assertEqual(
            self.receiver.get_block(1).dependencies, frozenset({1})
        )

    def test_equivocating_frame_with_bad_tag_never_reaches_conflict(self):
        frame = self.frame_by_seq(0)
        self.receiver.ingest_frame(frame)
        # 第二版标签非法：按坏帧拒绝，不构成 equivocation。
        alt = self.make_alt_version(frame)
        broken = Frame(
            alt.frame_type,
            alt.seq,
            alt.indices,
            alt.payload,
            bytes(32),  # 错误标签
            alt.line,
        )
        result = self.receiver.ingest_frame(broken)
        self.assertEqual(result.status, "bad_tag")
        self.assertEqual(self.receiver.conflicts, ())
        self.assertFalse(self.receiver.get_block(0).tainted)

    def test_pending_does_not_readmit_tainted_block(self):
        # b0 先进入待读队列；冲突发生后即使未 drain，也不能被读走。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.assertEqual(self.receiver.stats()["pending"], 1)
        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(0))
        )
        self.assertEqual(self.receiver.stats()["pending"], 0)
        self.assertEqual(self.receiver.drain_new(), ())
        # 块仍可经 published_blocks 查看，且带污染标记。
        b0 = self.receiver.get_block(0)
        self.assertTrue(b0.tainted)

    def test_two_data_frames_same_block_different_seq_are_contradiction(self):
        session = self.session
        self.receiver.ingest_frame(self.frame_by_seq(0))
        # 新序号、标签合法，但声称 b0 等于另一个值 => 同系数矛盾。
        other = bytes(
            b ^ 0x0F for b in session.blocks[0]
        )
        tag = compute_frame_tag(
            session.frame_key, 0, 77, (0,), other
        )
        rogue = Frame(0, 77, (0,), other, tag, 0)
        result = self.receiver.ingest_frame(rogue)
        self.assertEqual(result.status, "contradiction")
        # 原已发布块保持原值且干净。
        self.assertEqual(
            self.receiver.get_block(0).data, session.blocks[0]
        )
        self.assertFalse(self.receiver.get_block(0).tainted)
