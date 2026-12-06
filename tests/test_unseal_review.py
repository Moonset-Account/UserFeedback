"""门限解封复核主流程测试：逐份标注、冲突拒绝、达标恢复与实际编号。"""

import context  # noqa: F401
import unittest
from dataclasses import replace

from harness import fresh_setup, out_of_subgroup_element, tamper

from threshold_unseal import REASONS, review_unseal
from threshold_unseal.sharing import Share


def _verdict_by_index(result, index):
    return next(v for v in result.verdicts if v.index == index)


class TestHappyPath(unittest.TestCase):
    def test_three_of_five_succeeds_and_lists_used(self):
        s = fresh_setup(threshold=3, n=5)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), s.threshold,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        # 门限 3：恰好使用坐标最小的 3 份，编号可列出且确定。
        self.assertEqual(result.used_indexes, (0, 1, 2))
        self.assertEqual(result.used_coordinates, (1, 2, 3))
        self.assertTrue(all(v.valid for v in result.verdicts))
        self.assertEqual(result.derived_public_key, s.public_key)

    def test_exact_threshold_packets_succeed(self):
        s = fresh_setup(threshold=3, n=5)
        packets = [s.make_packet(i) for i in (0, 2, 4)]
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        self.assertEqual(result.used_indexes, (0, 1, 2))
        self.assertEqual(result.used_coordinates, (1, 3, 5))

    def test_one_of_one_threshold(self):
        s = fresh_setup(threshold=1, n=1)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 1,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        self.assertEqual(result.used_indexes, (0,))


class TestSingleInvalidShare(unittest.TestCase):
    def test_invalid_dleq_still_recovers_with_remaining(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 篡改保管员 1 的应答：其余 4 份合格，仍达门限。
        packets[1] = tamper(packets[1], response=(packets[1].transcript.response + 1) % s.group.q)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        bad = _verdict_by_index(result, 1)
        self.assertFalse(bad.valid)
        self.assertIn(REASONS.INVALID_DLEQ, bad.reasons)
        # 实际使用编号跳过了 1。
        self.assertNotIn(1, result.used_indexes)
        self.assertEqual(set(result.used_indexes), {0, 2, 3})
        self.assertEqual(result.used_coordinates, (1, 3, 4))
        # 其余 4 份全部合格。
        self.assertTrue(all(_verdict_by_index(result, i).valid for i in (0, 2, 3, 4)))

    def test_all_valid_subsets_recover_same_message(self):
        s = fresh_setup(threshold=3, n=5)
        packets_full = s.make_all_packets()
        messages = set()
        # 让不同的包失效，检查剩余合格份额恢复出的消息始终相同。
        for bad_index in range(5):
            packets = list(packets_full)
            packets[bad_index] = tamper(
                packets[bad_index],
                response=(packets[bad_index].transcript.response + 7) % s.group.q,
            )
            result = review_unseal(
                s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
            )
            self.assertTrue(result.accepted)
            messages.add(result.message)
        self.assertEqual(messages, {s.message})

    def test_three_invalid_below_threshold_rejected(self):
        # 门限 3：5 份中 3 份无效，仅剩 2 份合格，无法恢复。
        s = fresh_setup(threshold=3, n=5)
        original = s.make_all_packets()
        packets = list(original)
        for i in (0, 2, 3):
            packets[i] = tamper(
                original[i],
                response=(original[i].transcript.response + 1) % s.group.q,
            )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertFalse(result.accepted)
        self.assertIsNone(result.message)
        self.assertEqual(result.reason, REASONS.BELOW_THRESHOLD)
        self.assertEqual(result.used_indexes, ())
        for i in (0, 2, 3):
            self.assertIn(
                REASONS.INVALID_DLEQ, _verdict_by_index(result, i).reasons
            )
        # 合格的 2 份仍如实标记为有效。
        for i in (1, 4):
            self.assertTrue(_verdict_by_index(result, i).valid)


class TestCoordinateConflict(unittest.TestCase):
    def test_duplicate_coordinates_both_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 保管员 4（坐标 x=5）冒用保管员 1 的坐标 x=2：连同该坐标对应的
        # 份额与承诺一起重放（外观自洽，DLEQ 本身成立），复核仍须按
        # 坐标冲突拒绝双方。
        packets[4] = s.make_packet(
            4,
            share=Share(x=2, s=s.shares[1].s),
            commitment=s.commitments[1],
            holder_id="keeper-5",
        )
        self.assertEqual(packets[4].coordinate, packets[1].coordinate)
        self.assertNotEqual(packets[4].holder_id, packets[1].holder_id)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        for i in (1, 4):
            reasons = _verdict_by_index(result, i).reasons
            self.assertIn(REASONS.COORDINATE_CONFLICT, reasons)
        # 冲突双方都不得参与插值。
        for i in (1, 4):
            self.assertNotIn(i, result.used_indexes)
        # 剩余 0,2,3 三份合格，仍达门限。
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)
        self.assertEqual(set(result.used_indexes), {0, 2, 3})
        self.assertEqual(result.used_coordinates, (1, 3, 4))

    def test_three_way_conflict_all_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 保管员 3、4 都重放保管员 1 的坐标（x=2 不存在；此处统一冒用 x=2
        # 对应的保管员 2 份额），三方外观自洽但坐标全部冲突。
        packets[3] = s.make_packet(3, share=Share(x=2, s=s.shares[1].s), commitment=s.commitments[1])
        packets[4] = s.make_packet(4, share=Share(x=2, s=s.shares[1].s), commitment=s.commitments[1])
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        for i in (1, 3, 4):
            self.assertIn(
                REASONS.COORDINATE_CONFLICT, _verdict_by_index(result, i).reasons
            )
        # 仅剩 0 号(x1)与 2 号(x3)干净 -> 不足门限。
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, REASONS.BELOW_THRESHOLD)

    def test_zero_coordinate_flagged_bad_coordinate(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 零坐标包：用原份额值改坐标，承诺与解密仍自洽，仅坐标维度非法。
        packets[2] = s.make_packet(2, share=Share(x=0, s=s.shares[2].s), commitment=s.commitments[2])
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.BAD_COORDINATE, _verdict_by_index(result, 2).reasons
        )
        self.assertTrue(result.accepted)  # 其余 4 份仍达门限
        self.assertNotIn(2, result.used_indexes)

    def test_out_of_range_coordinate_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        packets[0] = tamper(packets[0], coordinate=s.group.q)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(REASONS.BAD_COORDINATE, _verdict_by_index(result, 0).reasons)


class TestSubgroupMembership(unittest.TestCase):
    def test_out_of_subgroup_partial_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        rogue = out_of_subgroup_element(s.group)
        # 封面包与笔录的局部解密同步替换为群外元素，保持两者一致，
        # 确保命中的是群成员检查而非笔录一致性检查。
        packets[2] = replace(
            packets[2],
            partial=rogue,
            transcript=replace(packets[2].transcript, partial=rogue),
        )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        reasons = _verdict_by_index(result, 2).reasons
        self.assertIn(REASONS.ELEMENT_OUT_OF_SUBGROUP, reasons)
        self.assertTrue(result.accepted)

    def test_out_of_subgroup_commitment_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        rogue = out_of_subgroup_element(s.group)
        packets[0] = replace(
            packets[0],
            commitment=rogue,
            transcript=replace(packets[0].transcript, commitment=rogue),
        )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.ELEMENT_OUT_OF_SUBGROUP,
            _verdict_by_index(result, 0).reasons,
        )

    def test_out_of_subgroup_verifier_u_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        rogue = out_of_subgroup_element(s.group)
        packets[1] = tamper(packets[1], verifier_u=rogue)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.ELEMENT_OUT_OF_SUBGROUP,
            _verdict_by_index(result, 1).reasons,
        )

    def test_ciphertext_outside_subgroup_rejected_upfront(self):
        s = fresh_setup(threshold=3, n=5)
        rogue = out_of_subgroup_element(s.group)
        bad_ct = s.ciphertext.__class__(c1=rogue, c2=s.ciphertext.c2)
        with self.assertRaises(ValueError):
            review_unseal(
                s.group, s.case_id, bad_ct, s.public_key,
                s.make_all_packets(), 3,
            )


class TestWrongCaseAndTranscript(unittest.TestCase):
    def test_wrong_case_id_transcript_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        packets[2] = s.make_packet(2, case_id="CASE-OTHER")
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(REASONS.WRONG_CASE, _verdict_by_index(result, 2).reasons)
        self.assertTrue(result.accepted)
        self.assertNotIn(2, result.used_indexes)

    def test_replayed_transcript_against_other_ciphertext_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 笔录来自另一份密文，却塞进本案的解封包；笔录在其原密文上下文里
        # 自洽，因此只命中错案/错密文检查，不产生额外的挑战不匹配。
        # 循环生成直到密文确实不同，避免小群随机指数碰撞导致偶发。
        from threshold_unseal import encrypt
        other_ct = None
        for _ in range(50):
            candidate = encrypt(s.group, s.public_key, s.message)
            if (candidate.c1, candidate.c2) != (
                s.ciphertext.c1,
                s.ciphertext.c2,
            ):
                other_ct = candidate
                break
        self.assertIsNotNone(other_ct)
        replayed = s.make_packet(0, ciphertext=other_ct)
        packets[0] = replayed
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        reasons = _verdict_by_index(result, 0).reasons
        self.assertIn(REASONS.WRONG_CASE, reasons)
        self.assertNotIn(REASONS.CHALLENGE_MISMATCH, reasons)
        self.assertTrue(result.accepted)  # 其余 4 份达门限
        self.assertNotIn(0, result.used_indexes)

    def test_spliced_transcript_triggers_challenge_mismatch(self):
        # 拼接笔录：先用异案编号生成自洽笔录，再把案件编号改回本案，
        # 错案检查放行后挑战重算应当不一致。枚举案件号直到挑战确实改变，
        # 避免小群上模 q 哈希偶发碰撞导致测试不稳定。
        from threshold_unseal.proof import derive_challenge

        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        spliced = None
        for suffix in range(1, 50):
            foreign = s.make_packet(1, case_id=f"CASE-SPLICED-{suffix}")
            candidate = replace(
                foreign,
                transcript=replace(foreign.transcript, case_id=s.case_id),
            )
            if derive_challenge(s.group, candidate.transcript) != candidate.transcript.challenge:
                spliced = candidate
                break
        self.assertIsNotNone(spliced)
        packets[1] = spliced
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.CHALLENGE_MISMATCH, _verdict_by_index(result, 1).reasons
        )

    def test_transcript_fields_detached_from_packet_flagged(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        # 封面包的承诺被换掉，笔录仍引用旧承诺：张冠李戴。
        # 乘生成元得到一个确定不同的子群元素（g 阶为素数 q）。
        detached_commitment = (
            packets[1].commitment * s.group.g
        ) % s.group.p
        self.assertNotEqual(detached_commitment, packets[1].commitment)
        packets[1] = tamper(packets[1], commitment=detached_commitment)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.TRANSCRIPT_MISMATCH, _verdict_by_index(result, 1).reasons
        )

    def test_tampered_verifier_u_breaks_challenge_binding(self):
        s = fresh_setup(threshold=3, n=5)
        packets = s.make_all_packets()
        packets[0] = tamper(
            packets[0], verifier_u=(packets[0].transcript.verifier_u * s.group.g) % s.group.p
        )
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 3,
        )
        self.assertIn(
            REASONS.CHALLENGE_MISMATCH, _verdict_by_index(result, 0).reasons
        )

    def test_unicode_case_id_roundtrip(self):
        s = fresh_setup(threshold=3, n=5, case_id="案件-阿尔法")
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key,
            s.make_all_packets(), 3,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.message, s.message)


class TestPublicKeyAndThreshold(unittest.TestCase):
    def test_wrong_expected_public_key_rejected(self):
        s = fresh_setup(threshold=3, n=5)
        # 取一个与真实秘密不同的标量构造错误公钥（仍是子群元素）。
        wrong_secret = (s.secret + 1) % (s.group.q - 1) + 1
        if wrong_secret == s.secret:
            wrong_secret = (wrong_secret + 1) % (s.group.q - 1) + 1
        wrong_key = pow(s.group.g, wrong_secret, s.group.p)
        self.assertNotEqual(wrong_key, s.public_key)
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, wrong_key,
            s.make_all_packets(), 3,
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, REASONS.PUBLIC_KEY_MISMATCH)
        self.assertEqual(result.derived_public_key, s.public_key)

    def test_invalid_threshold_rejected(self):
        s = fresh_setup(threshold=3, n=5)
        with self.assertRaises(ValueError):
            review_unseal(
                s.group, s.case_id, s.ciphertext, s.public_key,
                s.make_all_packets(), 0,
            )

    def test_holder_id_echoed_in_verdict(self):
        s = fresh_setup(threshold=2, n=3)
        packets = s.make_all_packets()
        result = review_unseal(
            s.group, s.case_id, s.ciphertext, s.public_key, packets, 2,
        )
        self.assertEqual(
            [v.holder_id for v in result.verdicts],
            ["keeper-1", "keeper-2", "keeper-3"],
        )


if __name__ == "__main__":
    unittest.main()
