"""边界条件测试：退化门限、单位元消息、越界标量、重复包等。"""

import context  # noqa: F401
import unittest
from dataclasses import replace

from harness import fresh_setup, make_group, out_of_subgroup_element, tamper

from threshold_unseal import REASONS, review_unseal
from threshold_unseal.sharing import Share


def _verdict(result, index):
    return next(v for v in result.verdicts if v.index == index)


class TestThresholdBoundaries(unittest.TestCase):
    def test_threshold_equals_n_all_required(self):
        # t == n：任意一份失效都无法恢复。
        s = fresh_setup(threshold=4, n=4)
        packets = s.make_all_packets()
        packets[1] = tamper(
            packets[1],
            response=(packets[1].transcript.response + 1) % s.group.q,
        )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 4,
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, REASONS.BELOW_THRESHOLD)

    def test_threshold_one_any_single_holder_suffices(self):
        # t == 1：任意单个合格包即可恢复。
        s = fresh_setup(threshold=1, n=5)
        for keep in range(5):
            packets = [s.make_packet(keep)]
            result = review_unseal(
                s.group, s.case_id, s.ciphertext, s.public_key, packets, 1,
            )
            self.assertTrue(result.accepted, msg=f"holder {keep}")
            self.assertEqual(result.message, s.message)

    def test_same_shares_work_for_higher_thresholds(self):
        # 按 t=2 分发的份额（一次多项式），用 2/3/4 份复核都能恢复；
        # 注意门限在分发时固定，不能用少于分发门限的份额恢复。
        s = fresh_setup(threshold=2, n=5)
        packets = s.make_all_packets()
        for t in (2, 3, 4):
            result = review_unseal(
                s.group, s.case_id, s.ciphertext, s.public_key, packets, t,
            )
            self.assertTrue(result.accepted, msg=f"threshold {t}")
            self.assertEqual(result.message, s.message)
            self.assertEqual(len(result.used_indexes), t)


class TestEdgeMessages(unittest.TestCase):
    def test_identity_element_message_roundtrips(self):
        # 单位元 1 是合法子群元素，可作为消息。
        s = fresh_setup(threshold=2, n=3, message=1)
        self.assertEqual(s.message, 1)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 2,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, 1)

    def test_message_equal_to_generator_roundtrips(self):
        s = fresh_setup(threshold=2, n=3, message=make_group().g)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 2,
        )
        self.assertEqual(result.message, s.group.g)

    def test_max_scalar_secret(self):
        group = make_group()
        s = fresh_setup(threshold=2, n=3, secret=group.q - 1)
        result = review_unseal(
            group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 2,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)

    def test_zero_secret_is_valid(self):
        # 秘密为 0 在数学上合法（公钥即单位元），库不应拒绝。
        group = make_group()
        s = fresh_setup(threshold=2, n=3, secret=0)
        self.assertEqual(s.public_key, 1)
        result = review_unseal(
            group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 2,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)


class TestMalformedScalars(unittest.TestCase):
    def setUp(self):
        self.s = fresh_setup(threshold=3, n=5)
        self.packets = self.s.make_all_packets()

    def test_response_out_of_scalar_range_flagged(self):
        packets = list(self.packets)
        packets[0] = tamper(packets[0], response=self.s.group.q)  # 越界上界
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        reasons = _verdict(result, 0).reasons
        # 标量越界与 DLEQ 失败被独立收集，审计可看到完整原因链。
        self.assertIn(REASONS.CHALLENGE_MISMATCH, reasons)
        self.assertIn(REASONS.INVALID_DLEQ, reasons)

    def test_negative_response_flagged(self):
        packets = list(self.packets)
        packets[0] = tamper(packets[0], response=-1)
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        self.assertFalse(_verdict(result, 0).valid)

    def test_verifier_nonce_tamper_flagged(self):
        packets = list(self.packets)
        packets[1] = tamper(
            packets[1],
            verifier_nonce=(packets[1].transcript.verifier_nonce + 1) % self.s.group.q,
        )
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        self.assertIn(REASONS.CHALLENGE_MISMATCH, _verdict(result, 1).reasons)

    def test_a_out_of_subgroup_flagged(self):
        packets = list(self.packets)
        rogue = out_of_subgroup_element(self.s.group)
        packets[2] = tamper(packets[2], a=rogue)
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.ELEMENT_OUT_OF_SUBGROUP, _verdict(result, 2).reasons
        )

    def test_b_out_of_subgroup_flagged(self):
        packets = list(self.packets)
        rogue = out_of_subgroup_element(self.s.group)
        packets[0] = tamper(packets[0], b=rogue)
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.ELEMENT_OUT_OF_SUBGROUP, _verdict(result, 0).reasons
        )

    def test_duplicate_identical_packet_conflicts_with_itself(self):
        # 同一解封包被提交两次：坐标冲突，两份都被标注。
        packets = list(self.packets)
        packets[3] = replace(packets[2])  # 与包 2 完全相同的坐标与内容
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        for i in (2, 3):
            self.assertIn(
                REASONS.COORDINATE_CONFLICT, _verdict(result, i).reasons
            )
        # 其余 0,1,4 三份仍达门限。
        self.assertTrue(result.accepted)

    def test_bad_coordinate_excluded_from_conflict_counting(self):
        # 零坐标包不参与坐标冲突统计。
        packets = list(self.packets)
        packets[4] = self.s.make_packet(
            4,
            share=Share(x=0, s=self.s.shares[4].s),
            commitment=self.s.commitments[4],
        )
        result = review_unseal(
            self.s.group, self.s.case_id, self.s.ciphertext,
            self.s.public_key, packets, 3,
        )
        reasons4 = _verdict(result, 4).reasons
        self.assertIn(REASONS.BAD_COORDINATE, reasons4)
        self.assertNotIn(REASONS.COORDINATE_CONFLICT, reasons4)


class TestDeterminismAcrossRuns(unittest.TestCase):
    def test_recovery_independent_of_packet_order(self):
        # 打乱提交顺序，恢复消息与使用坐标集合不变。
        s = fresh_setup(threshold=3, n=5)
        ordered = s.make_all_packets()
        shuffled = [ordered[i] for i in (4, 0, 3, 1, 2)]
        r1 = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, ordered, 3,
        )
        r2 = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, shuffled, 3,
        )
        self.assertEqual(r1.message, r2.message)
        self.assertEqual(r1.used_coordinates, r2.used_coordinates)
        # used_indexes 是输入列表下标，随顺序变化；坐标集合不变。
        self.assertEqual(set(r1.used_coordinates), {1, 2, 3})


if __name__ == "__main__":
    unittest.main()
