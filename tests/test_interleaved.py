"""交错场景与端到端复核测试：多种失效混合出现时的整体行为。"""

import context  # noqa: F401
import unittest
from dataclasses import replace

from harness import fresh_setup, out_of_subgroup_element, tamper

from threshold_unseal import REASONS, review_unseal
from threshold_unseal.sharing import Share


def _verdict(result, index):
    return next(v for v in result.verdicts if v.index == index)


class TestMixedInterleavedFailures(unittest.TestCase):
    def test_four_different_reasons_in_one_batch(self):
        """同一批 5 份包里同时出现四类失效，其余合格份额仍可恢复。"""
        s = fresh_setup(threshold=3, n=5)
        original = s.make_all_packets()
        packets = list(original)

        # 包 0：DLEQ 应答被篡改。
        packets[0] = tamper(
            original[0],
            response=(original[0].transcript.response + 1) % s.group.q,
        )
        # 包 1：错案笔录（异案重放）。
        packets[1] = s.make_packet(1, case_id="CASE-OTHER")
        # 包 2：群外元素（封面包与笔录同步替换）。
        rogue = out_of_subgroup_element(s.group)
        packets[2] = replace(
            original[2],
            partial=rogue,
            transcript=replace(original[2].transcript, partial=rogue),
        )
        # 包 3：坐标冲突——冒用保管员 4 的坐标 x=5（含配套份额与承诺）。
        packets[3] = s.make_packet(
            3,
            share=Share(x=5, s=s.shares[4].s),
            commitment=s.commitments[4],
            holder_id="keeper-4",
        )

        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )

        self.assertIn(REASONS.INVALID_DLEQ, _verdict(result, 0).reasons)
        self.assertIn(REASONS.WRONG_CASE, _verdict(result, 1).reasons)
        self.assertIn(REASONS.ELEMENT_OUT_OF_SUBGROUP, _verdict(result, 2).reasons)
        self.assertIn(REASONS.COORDINATE_CONFLICT, _verdict(result, 3).reasons)
        self.assertIn(REASONS.COORDINATE_CONFLICT, _verdict(result, 4).reasons)

        # 只有包 4 因冲突受牵连；合格份额不足 3 份 -> 拒绝恢复。
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, REASONS.BELOW_THRESHOLD)

    def test_mixed_failures_but_threshold_still_met(self):
        """两类失效混合，但合格份额仍达门限：恢复同一消息并列出编号。"""
        s = fresh_setup(threshold=3, n=6)
        original = s.make_all_packets()
        packets = list(original)

        packets[0] = tamper(
            original[0],
            response=(original[0].transcript.response + 1) % s.group.q,
        )
        packets[1] = s.make_packet(1, case_id="CASE-OTHER")

        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        # 实际使用的是前三个合格包（下标 2,3,4，坐标 3,4,5）。
        self.assertEqual(result.used_indexes, (2, 3, 4))
        self.assertEqual(result.used_coordinates, (3, 4, 5))
        self.assertFalse(_verdict(result, 0).valid)
        self.assertFalse(_verdict(result, 1).valid)
        self.assertTrue(all(_verdict(result, i).valid for i in (2, 3, 4, 5)))

    def test_repeated_reviews_are_deterministic(self):
        """同一批包重复复核，结论与使用编号完全一致。"""
        s = fresh_setup(threshold=3, n=5)
        original = s.make_all_packets()
        packets = list(original)
        packets[2] = tamper(
            original[2],
            response=(original[2].transcript.response + 1) % s.group.q,
        )
        first = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        second = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertEqual(first.accepted, second.accepted)
        self.assertEqual(first.message, second.message)
        self.assertEqual(first.used_indexes, second.used_indexes)
        self.assertEqual(
            tuple(v.reasons for v in first.verdicts),
            tuple(v.reasons for v in second.verdicts),
        )

    def test_extra_qualified_packets_are_ignored_deterministically(self):
        """合格份额超过门限时，按坐标升序取前 t 份，其余不参与插值。"""
        s = fresh_setup(threshold=2, n=5)
        packets = s.make_all_packets()
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 2,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.used_coordinates, (1, 2))
        self.assertEqual(result.used_indexes, (0, 1))
        self.assertEqual(result.message, s.message)

    def test_multiple_reasons_collected_on_one_packet(self):
        """单份包可同时携带多个失效原因，全部如实列出。"""
        s = fresh_setup(threshold=3, n=5)
        original = s.make_all_packets()
        packets = list(original)
        rogue = out_of_subgroup_element(s.group)
        # 同时是群外元素、案件编号错误。
        packets[0] = replace(
            original[0],
            partial=rogue,
            transcript=replace(
                original[0].transcript, partial=rogue, case_id="CASE-OTHER"
            ),
        )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        reasons = _verdict(result, 0).reasons
        self.assertIn(REASONS.ELEMENT_OUT_OF_SUBGROUP, reasons)
        self.assertIn(REASONS.WRONG_CASE, reasons)
        self.assertGreaterEqual(len(reasons), 2)
        # 其余 4 份仍达门限。
        self.assertTrue(result.accepted)

    def test_empty_packet_batch_rejected(self):
        s = fresh_setup(threshold=3, n=5)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, [], 3,
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, REASONS.BELOW_THRESHOLD)
        self.assertEqual(result.verdicts, ())


class TestEndToEndRounds(unittest.TestCase):
    def test_full_manual_round_trip(self):
        """不走测试设施的便捷方法，按公开 API 手工走完全流程。"""
        from threshold_unseal import (
            Ciphertext,
            GroupParams,
            HolderPacket,
            Transcript,
            build_transcript,
            deal_shares,
            encrypt,
            review_unseal,
            verifier_commitment,
        )
        from threshold_unseal.elgamal import partial_decryption
        from harness import make_group

        group: GroupParams = make_group()
        case_id = "CASE-E2E"
        secret, shares, commitments = deal_shares(group, 2, [10, 20, 30])
        public_key = pow(group.g, secret, group.p)
        message = pow(group.g, 123, group.p)
        ciphertext: Ciphertext = encrypt(group, public_key, message)

        packets = []
        for i, (share, commitment) in enumerate(zip(shares, commitments)):
            partial = partial_decryption(group, ciphertext, share)
            u, e0 = verifier_commitment(group)
            transcript: Transcript = build_transcript(
                group, case_id, ciphertext, share, commitment, partial, u, e0,
            )
            packets.append(
                HolderPacket(
                    holder_id=f"m-{i}",
                    coordinate=share.x,
                    commitment=commitment,
                    partial=partial,
                    transcript=transcript,
                )
            )

        result = review_unseal(
            group, case_id, ciphertext, public_key, packets, 2,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, message)
        self.assertEqual(result.used_coordinates, (10, 20))
        # 非连续坐标也能正确插值。
        self.assertEqual(len(result.verdicts), 3)


if __name__ == "__main__":
    unittest.main()
