"""冲突与负向场景：equivocation、矛盾等式、坏帧、结构非法。"""

from _helpers import SecurecastTestCase
from securecast import (
    FRAME_TYPE_XOR,
    Frame,
    TaintReason,
    compute_frame_tag,
)
from securecast.crypto import xor_blocks
from securecast.samples import flip_frame_tag, mutate_frame_payload


class EquivocationTest(SecurecastTestCase):
    def test_post_publish_conflict_marks_dependent_blocks(self):
        session = self.session
        # 先让 b0、b1 直接发布，b2 经 XOR(0,1,2) 唯一恢复并发布。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[0])
        )
        self.receiver.drain_new()
        self.assertEqual(
            self.receiver.get_block(2).dependencies,
            frozenset({0, 1, session.xor_seqs[0]}),
        )

        # 同序号 0 出现第二个标签合法、内容不同的版本。
        alt = self.make_alt_version(self.frame_by_seq(0))
        result = self.receiver.ingest_frame(alt)
        self.assertEqual(result.status, "equivocation")

        # 冲突依据完整保留：两个版本都可查。
        self.assertEqual(len(self.receiver.conflicts), 1)
        record = self.receiver.conflicts[0]
        self.assertEqual(record.seq, 0)
        self.assertEqual(len(record.frames), 2)
        self.assertNotEqual(record.first.payload, record.second.payload)
        self.assertIn(0, self.receiver.conflicted_sequences)

        # b0 无法再被剩余等式唯一确定；b2 的推导依赖帧 0。
        b0 = self.receiver.get_block(0)
        b2 = self.receiver.get_block(2)
        self.assertTrue(b0.tainted)
        self.assertTrue(b2.tainted)
        self.assertIn(TaintReason.UNDETERMINED.value, b0.taint_reasons)
        self.assertIn(TaintReason.EQUIVOCATION.value, b2.taint_reasons)
        # 独立分量 b1 不受影响。
        b1 = self.receiver.get_block(1)
        self.assertFalse(b1.tainted)

        # 污染块不会作为“新块”再次释放。
        self.assertEqual(self.receiver.drain_new(), ())

    def test_independent_components_keep_processing_after_conflict(self):
        session = self.session
        # 先完整发布 b0、b1、b2 子系统。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[0])
        )
        self.receiver.drain_new()

        # 在帧 0 上制造冲突。
        self.receiver.ingest_frame(
            self.make_alt_version(self.frame_by_seq(0))
        )

        # 与冲突无关的 b3、b4、b5 及 XOR(2,3)、XOR(4,5) 照常处理。
        for seq in (3, 4, 5):
            result = self.receiver.ingest_frame(self.frame_by_seq(seq))
            self.assertTrue(result.accepted)
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[2])
        )
        for index in (3, 4, 5):
            block = self.receiver.get_block(index)
            self.assertIsNotNone(block)
            self.assertFalse(block.tainted)

        # 新发布的独立块仍可被阅读端取走（每块一次）。
        drained = self.receiver.drain_new()
        self.assertEqual(sorted(b.index for b in drained), [3, 4, 5])
        self.assertEqual(self.receiver.drain_new(), ())

    def test_pre_publish_conflict_quarantines_equation(self):
        session = self.session
        # 不先发 DATA 帧；直接制造序号 4 的双版本冲突。
        original = self.frame_by_seq(4)
        alt = self.make_alt_version(original)
        first = self.receiver.ingest_frame(original)
        self.assertEqual(first.status, "accepted")
        second = self.receiver.ingest_frame(alt)
        self.assertEqual(second.status, "equivocation")

        # 冲突序号的等式被隔离：b4 已发布过，保留但标记为不可确定；
        # 仅凭 XOR(4,5) 无法确定 b5，故 b5 从未发布。
        self.receiver.ingest_frame(
            self.frame_by_seq(session.xor_seqs[2])
        )
        tainted_b4 = self.receiver.get_block(4)
        self.assertIsNotNone(tainted_b4)
        self.assertTrue(tainted_b4.tainted)
        self.assertIn(
            TaintReason.UNDETERMINED.value, tainted_b4.taint_reasons
        )
        self.assertIsNone(self.receiver.get_block(5))
        # 污染块不会作为新块二次释放。
        self.assertEqual(self.receiver.drain_new(), ())

        # 独立的 b0 仍可正常发布。
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.assertEqual(
            self.receiver.get_block(0).data, session.blocks[0]
        )
        self.assertFalse(self.receiver.get_block(0).tainted)

    def test_xor_frame_equivocation_taints_recovered_block(self):
        session = self.session
        xor_frame = self.frame_by_seq(session.xor_seqs[0])  # XOR(0,1,2)
        self.receiver.ingest_frame(self.frame_by_seq(0))
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(xor_frame)
        self.receiver.drain_new()
        self.assertIsNotNone(self.receiver.get_block(2))

        # XOR 帧本身出现同序号双版本。
        self.receiver.ingest_frame(self.make_alt_version(xor_frame))
        b2 = self.receiver.get_block(2)
        self.assertTrue(b2.tainted)
        self.assertIn(TaintReason.EQUIVOCATION.value, b2.taint_reasons)
        # b0、b1 由各自 DATA 帧独立支撑，保持干净。
        self.assertFalse(self.receiver.get_block(0).tainted)
        self.assertFalse(self.receiver.get_block(1).tainted)

    def test_second_conflict_keeps_all_evidence(self):
        original = self.frame_by_seq(0)
        self.receiver.ingest_frame(original)
        self.receiver.ingest_frame(self.make_alt_version(original))
        third = self.make_alt_data_frame(
            0, 0, bytes([0x11]) * self.session.manifest.block_size
        )
        result = self.receiver.ingest_frame(third)
        # 第三个不同版本仍是冲突；同一序号只保留一条冲突依据，
        # 但全部版本证据继续累积。
        self.assertEqual(result.status, "equivocation")
        self.assertEqual(len(self.receiver.conflicts), 1)
        self.assertEqual(
            len(self.receiver._frame_versions[0]), 3  # noqa: SLF001
        )
        self.assertEqual(self.receiver.conflicts[0].seq, 0)


class ContradictionTest(SecurecastTestCase):
    def test_authenticated_but_contradictory_equation_rejected(self):
        session = self.session
        # 已认证等式：XOR(0,1,2) 与 DATA b1、b2，唯一确定 b0。
        self.receiver.ingest_frame(self.frame_by_seq(1))
        self.receiver.ingest_frame(self.frame_by_seq(2))
        good_xor = self.frame_by_seq(session.xor_seqs[0])
        self.receiver.ingest_frame(good_xor)
        self.assertEqual(
            self.receiver.get_block(0).data, session.blocks[0]
        )

        # 新帧使用全新序号、标签合法，但系数相同、右端不同 => 矛盾。
        wrong_rhs = bytes(
            b ^ 0x77 for b in good_xor.payload
        )
        tag = compute_frame_tag(
            session.frame_key,
            FRAME_TYPE_XOR,
            99,
            good_xor.indices,
            wrong_rhs,
        )
        bad = Frame(
            FRAME_TYPE_XOR, 99, good_xor.indices, wrong_rhs, tag, 1
        )
        result = self.receiver.ingest_frame(bad)
        self.assertEqual(result.status, "contradiction")
        self.assertFalse(result.accepted)
        self.assertEqual(len(self.receiver.inconsistencies), 1)
        # 已发布结果不受矛盾帧影响，且矛盾帧未进入等式集合。
        self.assertEqual(
            self.receiver.get_block(0).data, session.blocks[0]
        )
        self.assertEqual(self.receiver.stats()["active_equations"], 3)


class InvalidFrameTest(SecurecastTestCase):
    def test_bad_tag_frame_is_rejected(self):
        frame = flip_frame_tag(self.frame_by_seq(0))
        result = self.receiver.ingest_frame(frame)
        self.assertEqual(result.status, "bad_tag")
        self.assertFalse(result.accepted)
        self.assertEqual(self.receiver.published_blocks(), ())
        self.assertEqual(len(self.receiver.rejected_frames), 1)

    def test_mutated_payload_fails_authentication(self):
        frame = mutate_frame_payload(self.frame_by_seq(0))
        result = self.receiver.ingest_frame(frame)
        self.assertEqual(result.status, "bad_tag")
        self.assertIsNone(self.receiver.get_block(0))

    def test_wrong_payload_size_rejected(self):
        frame = self.frame_by_seq(0)
        bad = Frame(
            frame.frame_type,
            frame.seq,
            frame.indices,
            frame.payload + b"extra",
            frame.tag,
            frame.line,
        )
        result = self.receiver.ingest_frame(bad)
        self.assertEqual(result.status, "invalid_frame")

    def test_index_out_of_manifest_range_rejected(self):
        session = self.session
        n = session.manifest.block_count
        payload = bytes(session.manifest.block_size)
        tag = compute_frame_tag(
            session.frame_key, FRAME_TYPE_XOR, 50, (0, n), payload
        )
        bad = Frame(FRAME_TYPE_XOR, 50, (0, n), payload, tag, 1)
        result = self.receiver.ingest_frame(bad)
        self.assertEqual(result.status, "invalid_frame")

    def test_data_frame_with_multiple_indices_rejected(self):
        session = self.session
        payload = xor_blocks([session.blocks[0], session.blocks[1]])
        tag = compute_frame_tag(
            session.frame_key, FRAME_TYPE_XOR, 60, (0, 1), payload
        )
        # 类型标为 DATA 却带两个成员。
        bad = Frame(0, 60, (0, 1), payload, tag, 0)
        result = self.receiver.ingest_frame(bad)
        self.assertEqual(result.status, "invalid_frame")

    def test_xor_frame_with_duplicated_members_rejected(self):
        session = self.session
        payload = bytes(session.manifest.block_size)
        tag = compute_frame_tag(
            session.frame_key, FRAME_TYPE_XOR, 61, (2, 2), payload
        )
        bad = Frame(FRAME_TYPE_XOR, 61, (2, 2), payload, tag, 1)
        result = self.receiver.ingest_frame(bad)
        self.assertEqual(result.status, "invalid_frame")

    def test_rejected_frame_never_affects_later_processing(self):
        # 坏帧在前、合法帧在后，合法帧正常发布。
        self.receiver.ingest_frame(
            flip_frame_tag(self.frame_by_seq(0))
        )
        result = self.receiver.ingest_frame(self.frame_by_seq(0))
        self.assertEqual(result.status, "accepted")
        self.assertEqual(len(self.receiver.drain_new()), 1)
