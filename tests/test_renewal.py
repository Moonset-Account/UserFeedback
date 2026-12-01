"""续证判定模块的单元测试（本地合成数据）。

运行：python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from renewal import (  # noqa: E402
    AlgorithmPolicy,
    Receipt,
    RenewalResult,
    SignatureInfo,
    Verdict,
    evaluate,
    issuance_interval,
)

DOC = "doc"
SIG = "signature"

# 统一策略：
#   H-OLD  散列，T=200 退役        H-MID  散列，T=250 退役
#   H-NEW  散列，T=1000 退役       H-IMM  散列，不退役
#   SIG-OLD 签名，T=500 退役       SIG-NEW 签名，不退役
#   SIG-RCPT 回执签名，T=300 退役
POLICY = AlgorithmPolicy(
    hash_retirement={"H-OLD": 200.0, "H-MID": 250.0, "H-NEW": 1000.0,
                     "H-IMM": None},
    sig_retirement={"SIG-OLD": 500.0, "SIG-NEW": None, "SIG-RCPT": 300.0},
)


def sig_info(sig_alg="SIG-NEW", cb=0.0, ca=1000.0):
    return SignatureInfo(sig_alg=sig_alg, cert_not_before=cb, cert_not_after=ca)


class TestBasicVerdicts(unittest.TestCase):
    """正常场景：三档结论各就其位。"""

    def test_certainly_valid_single_anchor(self):
        # 散列与签名算法均不退役，锚点回执时间在偏差最坏情况下仍 ≤ 证书终点
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1",))
        self.assertIsNone(res.skew_witness)
        self.assertEqual(res.time_choices["r1"], (90.0, 110.0))

    def test_possibly_valid_due_to_skew(self):
        # 证书终点 105：标明 100、偏差 ±10 ⇒ 最坏 110 > 105 不必然，
        # 但取 δ ≤ 5 即可成立 ⇒ 仅可能有效
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(ca=105.0), [r1], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.POSSIBLY_VALID)
        self.assertEqual(res.receipts, ("r1",))
        w = res.skew_witness["A"]
        self.assertGreaterEqual(w, -10.0)
        self.assertLessEqual(w, 10.0)
        self.assertLessEqual(100.0 + w, 105.0)  # witness 真实时刻满足证书约束
        t = res.time_choices["r1"]
        self.assertEqual(t[0], t[1])
        self.assertAlmostEqual(t[0], 100.0 + w)

    def test_no_chain_cert_expired(self):
        # 真实时刻最早 90，仍晚于证书终点 85 ⇒ 任何偏差都救不回
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(ca=85.0), [r1], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)
        self.assertEqual(res.receipts, ())
        self.assertTrue(res.detail)

    def test_no_receipts_no_chain(self):
        res = evaluate(DOC, sig_info(), [], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_cert_boundary_inclusive(self):
        # 回执真实时刻恰等于证书终点：证书规则不受算法退役边界规则影响，≤ 即可
        r1 = Receipt("r1", "A", 1000.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(ca=1000.0), [r1], POLICY, {"A": 0.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)


class TestSignatureAlgorithmRetirement(unittest.TestCase):
    """规则一：签名算法退役前必须已有受信回执固化那次签名。"""

    def test_sig_fixed_before_retirement(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(sig_alg="SIG-OLD"), [r1], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1",))

    def test_sig_fixed_only_after_retirement_no_chain(self):
        # 唯一覆盖签名的回执标明 600 > T=500，偏差 ±10 也压不回 ⇒ 无可行链
        r1 = Receipt("r1", "A", 600.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(sig_alg="SIG-OLD"), [r1], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_sig_fixed_exactly_at_boundary_no_chain(self):
        # 标明时刻恰等于退役时刻 ⇒ 按退役后规则 ⇒ 不能承担固化角色
        r1 = Receipt("r1", "A", 500.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(sig_alg="SIG-OLD"), [r1], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_sig_retires_after_eval_date_no_fix_needed(self):
        # 评估日 400 早于退役 500：签名算法在评估日仍有效，无需固化回执
        r1 = Receipt("r1", "A", 300.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(sig_alg="SIG-OLD"), [r1], POLICY,
                       {"A": 10.0}, 400.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)


class TestHashRenewal(unittest.TestCase):
    """规则二：散列退役前须用仍有效的新散列重新覆盖材料与旧证明。"""

    def _r1(self):
        return Receipt("r1", "A", 100.0, "H-OLD", {DOC, SIG})

    def test_renewal_chain_certainly_valid(self):
        r2 = Receipt("r2", "A", 150.0, "H-NEW", {DOC, "r1"})
        res = evaluate(DOC, sig_info(), [self._r1(), r2], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1", "r2"))

    def test_digest_only_renewal_invalid(self):
        # 仅给旧摘要再盖时间戳（不覆盖原始材料）⇒ 续证无效
        r2 = Receipt("r2", "A", 150.0, "H-NEW", {"r1"})
        res = evaluate(DOC, sig_info(), [self._r1(), r2], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_renewal_after_hash_retirement_no_chain(self):
        # 续盖回执标明 250 > T(H-OLD)=200 ⇒ 退役后才盖 ⇒ 无效
        r2 = Receipt("r2", "A", 250.0, "H-NEW", {DOC, "r1"})
        res = evaluate(DOC, sig_info(), [self._r1(), r2], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_renewal_exactly_at_boundary_no_chain(self):
        # 续盖回执标明时刻恰等于旧散列退役时刻 ⇒ 按退役后规则 ⇒ 无效
        r2 = Receipt("r2", "A", 200.0, "H-NEW", {DOC, "r1"})
        res = evaluate(DOC, sig_info(), [self._r1(), r2], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_receipt_created_at_own_hash_boundary_invalid(self):
        # 回执自身标明时刻恰等于其所用散列的退役时刻 ⇒ 该回执无效
        r1 = Receipt("r1", "A", 200.0, "H-OLD", {DOC, SIG})
        res = evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)

    def test_no_renewal_needed_before_retirement_date(self):
        # 评估日 150 早于 H-OLD 退役 200 ⇒ 无需续盖，单回执即可
        res = evaluate(DOC, sig_info(), [self._r1()], POLICY,
                       {"A": 10.0}, 150.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1",))

    def test_missing_renewal_no_chain(self):
        # 散列已退役却没有任何续盖回执
        res = evaluate(DOC, sig_info(), [self._r1()], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)


class TestReceiptSigAlgRenewal(unittest.TestCase):
    """回执自身签名算法退役：退役前须被后续回执覆盖（不要求重盖材料）。"""

    def test_receipt_sig_covered_before_retirement(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG}, sig_alg="SIG-RCPT")
        r2 = Receipt("r2", "A", 200.0, "H-IMM", {"r1"})
        res = evaluate(DOC, sig_info(), [r1, r2], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1", "r2"))

    def test_receipt_sig_uncovered_no_chain(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG}, sig_alg="SIG-RCPT")
        res = evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)


class TestInterleavedChain(unittest.TestCase):
    """交错情况：多级续盖，一张回执同时履行散列续盖与签名固化两项义务。"""

    def test_multi_level_interleaved_chain(self):
        r1 = Receipt("r1", "A", 100.0, "H-OLD", {DOC, SIG})
        # r2 续盖 r1，但自身散列 H-MID(T=250) 与签名 SIG-RCPT(T=300) 均将退役
        r2 = Receipt("r2", "A", 150.0, "H-MID", {DOC, "r1"}, sig_alg="SIG-RCPT")
        # r3 只覆盖 r2（不覆盖 r1），一次性履行 renew(r2) 与 sigcov(r2)，
        # 因此三级链 {r1, r2, r3} 缺一不可
        r3 = Receipt("r3", "A", 180.0, "H-NEW", {DOC, "r2"})
        res = evaluate(DOC, sig_info(), [r1, r2, r3], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(res.receipts, ("r1", "r2", "r3"))

    def test_interleaved_chain_broken_level_no_chain(self):
        # r3 虽覆盖 {材料, r2}，但标明 260 ⇒ 真实时刻最早 250，
        # 无法严格早于 H-MID 的退役时刻 250 ⇒ 中间级续盖断裂
        r1 = Receipt("r1", "A", 100.0, "H-OLD", {DOC, SIG})
        r2 = Receipt("r2", "A", 150.0, "H-MID", {DOC, "r1"}, sig_alg="SIG-RCPT")
        r3 = Receipt("r3", "A", 260.0, "H-NEW", {DOC, "r2"})
        res = evaluate(DOC, sig_info(), [r1, r2, r3], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)


class TestMinimality(unittest.TestCase):
    """返回能支撑结论的最少回执。"""

    def test_minimal_single_anchor_among_alternatives(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        r2 = Receipt("r2", "A", 90.0, "H-IMM", {DOC, SIG})
        res = evaluate(DOC, sig_info(), [r1, r2], POLICY, {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(len(res.receipts), 1)

    def test_minimal_renewal_choice(self):
        r1 = Receipt("r1", "A", 100.0, "H-OLD", {DOC, SIG})
        r2 = Receipt("r2", "A", 150.0, "H-NEW", {DOC, "r1"})
        r3 = Receipt("r3", "A", 160.0, "H-NEW", {DOC, "r1"})
        res = evaluate(DOC, sig_info(), [r1, r2, r3], POLICY,
                       {"A": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.CERTAINLY_VALID)
        self.assertEqual(len(res.receipts), 2)
        self.assertIn("r1", res.receipts)


class TestTwoInstitutionsSkew(unittest.TestCase):
    """题面要求的校验例：两个机构各自偏移可以解释，放回同一机构却矛盾。

    r1(机构A, 标明100) 被 r2(机构B, 标明95) 续盖；覆盖时序要求
    t(r2) > t(r1)，即 δ_B - δ_A > 5。两机构独立偏移时取
    δ_A=-10, δ_B=+10 即可解释；若同属一个机构则 δ_B-δ_A=0，矛盾。
    """

    def _receipts(self, same_institution=False):
        r1 = Receipt("r1", "A", 100.0, "H-OLD", {DOC, SIG})
        inst2 = "A" if same_institution else "B"
        r2 = Receipt("r2", inst2, 95.0, "H-NEW", {DOC, "r1"})
        return [r1, r2]

    def test_two_institutions_explainable(self):
        res = evaluate(DOC, sig_info(), self._receipts(False), POLICY,
                       {"A": 10.0, "B": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.POSSIBLY_VALID)
        self.assertEqual(res.receipts, ("r1", "r2"))
        w = res.skew_witness
        self.assertGreater(95.0 + w["B"], 100.0 + w["A"])  # 时序成立
        self.assertLessEqual(95.0 + w["B"], 200.0)         # 续盖早于退役
        for v in w.values():
            self.assertGreaterEqual(v, -10.0)
            self.assertLessEqual(v, 10.0)

    def test_same_institution_contradictory(self):
        res = evaluate(DOC, sig_info(), self._receipts(True), POLICY,
                       {"A": 10.0, "B": 10.0}, 900.0)
        self.assertEqual(res.verdict, Verdict.NO_CHAIN)
        self.assertEqual(res.receipts, ())


class TestValidation(unittest.TestCase):
    """输入校验：策略缺项、机构缺偏差、悬空覆盖等一律报错。"""

    def test_unknown_hash_alg_rejected(self):
        r1 = Receipt("r1", "A", 100.0, "H-UNKNOWN", {DOC, SIG})
        with self.assertRaises(ValueError):
            evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)

    def test_unknown_institution_rejected(self):
        r1 = Receipt("r1", "Z", 100.0, "H-IMM", {DOC, SIG})
        with self.assertRaises(ValueError):
            evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)

    def test_dangling_cover_rejected(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, "r99"})
        with self.assertRaises(ValueError):
            evaluate(DOC, sig_info(), [r1], POLICY, {"A": 10.0}, 900.0)

    def test_duplicate_rid_rejected(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        r2 = Receipt("r1", "A", 90.0, "H-IMM", {DOC, SIG})
        with self.assertRaises(ValueError):
            evaluate(DOC, sig_info(), [r1, r2], POLICY, {"A": 10.0}, 900.0)

    def test_issuance_interval_helper(self):
        r1 = Receipt("r1", "A", 100.0, "H-IMM", {DOC, SIG})
        self.assertEqual(issuance_interval(r1, {"A": 10.0}), (90.0, 110.0))


if __name__ == "__main__":
    unittest.main()
