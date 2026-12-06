"""ElGamal 门限解密原语与 DLEQ 两阶段证明测试。"""

import context  # noqa: F401
import unittest

from harness import fresh_setup, out_of_subgroup_element

from threshold_unseal import (
    Share,
    encrypt,
    recover_shared_secret,
    decrypt_message,
    build_transcript,
    derive_challenge,
    verify_dleq,
    verifier_commitment,
)
from threshold_unseal.elgamal import partial_decryption


class TestElGamal(unittest.TestCase):
    def setUp(self):
        self.setup = fresh_setup(threshold=3, n=5)
        self.group = self.setup.group

    def test_encrypt_outputs_are_subgroup_elements(self):
        ct = self.setup.ciphertext
        self.assertTrue(self.group.in_subgroup(ct.c1))
        self.assertTrue(self.group.in_subgroup(ct.c2))

    def test_threshold_decryption_roundtrip(self):
        s = self.setup
        used = [
            (s.shares[i].x, partial_decryption(s.group, s.ciphertext, s.shares[i]))
            for i in (0, 2, 4)
        ]
        message = decrypt_message(s.group, s.ciphertext, used)
        self.assertEqual(message, s.message)

    def test_distinct_qualified_subsets_recover_same_message(self):
        s = self.setup
        results = set()
        for subset in ((0, 1, 2), (1, 3, 4), (0, 2, 4)):
            used = [
                (s.shares[i].x, partial_decryption(s.group, s.ciphertext, s.shares[i]))
                for i in subset
            ]
            results.add(decrypt_message(s.group, s.ciphertext, used))
        self.assertEqual(results, {s.message})

    def test_recover_shared_secret_equals_public_key_power(self):
        s = self.setup
        used = [
            (s.shares[i].x, partial_decryption(s.group, s.ciphertext, s.shares[i]))
            for i in (0, 1, 3)
        ]
        shared = recover_shared_secret(s.group, s.ciphertext, used)
        # y^r = (g^f0)^r = (g^r)^f0 = c1^f0。
        self.assertEqual(shared, pow(s.ciphertext.c1, s.secret, s.group.p))

    def test_encrypt_rejects_outside_message(self):
        bad = out_of_subgroup_element(self.group)
        with self.assertRaises(ValueError):
            encrypt(self.group, self.setup.public_key, bad)

    def test_zero_randomness_rejected(self):
        with self.assertRaises(ValueError):
            encrypt(
                self.group,
                self.setup.public_key,
                self.setup.message,
                randomness=0,
            )


class TestDLEQProof(unittest.TestCase):
    def setUp(self):
        self.setup = fresh_setup(threshold=3, n=5)
        self.group = self.setup.group
        self.packet = self.setup.make_packet(0)
        self.transcript = self.packet.transcript

    def test_honest_proof_verifies(self):
        self.assertTrue(verify_dleq(self.group, self.transcript))

    def test_challenge_is_deterministic_from_transcript(self):
        self.assertEqual(
            derive_challenge(self.group, self.transcript),
            self.transcript.challenge,
        )

    def test_verifier_commitment_structure(self):
        group = self.group
        u, e0 = verifier_commitment(group)
        self.assertTrue(group.in_subgroup(u))
        self.assertEqual(pow(group.g, e0, group.p), u)
        self.assertTrue(1 <= e0 < group.q)

    def test_verifier_opening_binds_to_u(self):
        # 审计方私有随机数被替换：承诺打开失败，整个证明不成立。
        t = self.transcript
        tampered = t.__class__(
            **{**t.__dict__, "verifier_nonce": (t.verifier_nonce + 1) % self.group.q}
        )
        self.assertFalse(verify_dleq(self.group, tampered))

    def test_tampered_response_fails(self):
        bad = self.setup.make_packet(0)
        tampered = bad.transcript.__class__(
            **{**bad.transcript.__dict__, "response": (bad.transcript.response + 1) % self.group.q}
        )
        self.assertFalse(verify_dleq(self.group, tampered))

    def test_tampered_partial_fails_algebra(self):
        # 只改局部解密 d_i：与承诺不再共享离散对数，DLEQ 等式失败。
        bad = self.setup.make_packet(1)
        d = bad.partial
        tampered = bad.transcript.__class__(
            **{**bad.transcript.__dict__, "partial": (d * self.group.g) % self.group.p}
        )
        self.assertFalse(verify_dleq(self.group, tampered))

    def test_tampered_commitment_fails_algebra(self):
        bad = self.setup.make_packet(1)
        c = bad.transcript.commitment
        tampered = bad.transcript.__class__(
            **{**bad.transcript.__dict__, "commitment": (c * self.group.g) % self.group.p}
        )
        self.assertFalse(verify_dleq(self.group, tampered))

    def test_challenge_binding_to_case_id(self):
        # 固定一条自洽笔录，只替换案件编号，枚举到重算挑战确定变化为止，
        # 从而确定性地证明案件编号是挑战哈希的输入（异案笔录无法冒充本案）。
        s = self.setup
        original = s.make_packet(0, case_id=s.case_id).transcript
        self.assertTrue(verify_dleq(s.group, original))
        original_challenge = derive_challenge(s.group, original)

        changed = None
        for suffix in range(1, 100):
            candidate = original.__class__(
                **{**original.__dict__, "case_id": f"CASE-OTHER-{suffix}"}
            )
            if derive_challenge(s.group, candidate) != original_challenge:
                changed = candidate
                break
        self.assertIsNotNone(changed)
        self.assertNotEqual(
            derive_challenge(s.group, changed), original_challenge
        )

    def test_challenge_binding_to_ciphertext(self):
        # 固定一条自洽笔录，只替换密文分量，枚举到重算挑战确定变化为止，
        # 确定性地证明密文 (c1, c2) 参与挑战绑定。
        s = self.setup
        original = s.make_packet(0).transcript
        self.assertTrue(verify_dleq(s.group, original))
        original_challenge = derive_challenge(s.group, original)

        changed = None
        for _ in range(100):
            other_ct = encrypt(s.group, s.public_key, s.message)
            if (other_ct.c1, other_ct.c2) == (s.ciphertext.c1, s.ciphertext.c2):
                continue
            candidate = original.__class__(
                **{
                    **original.__dict__,
                    "c1": other_ct.c1,
                    "c2": other_ct.c2,
                }
            )
            if derive_challenge(s.group, candidate) != original_challenge:
                changed = candidate
                break
        self.assertIsNotNone(changed)
        self.assertNotEqual(
            derive_challenge(s.group, changed), original_challenge
        )

    def test_challenge_binding_to_both_parties_commitments(self):
        s = self.setup
        t = self.transcript

        def with_field_changed(field: str):
            """枚举替换值，找到一个确定使挑战改变的群元素。

            小群上哈希结果模 q 可能偶发碰撞，因此不能假设任意替换都
            改变挑战；逐值搜索直到哈希确实不同，测试才是确定性的。
            """
            original = getattr(t, field)
            base_challenge = derive_challenge(s.group, t)
            for delta in range(1, s.group.q):
                candidate = (original * pow(s.group.g, delta, s.group.p)) % s.group.p
                if candidate == original:
                    continue
                changed = t.__class__(**{**t.__dict__, field: candidate})
                if derive_challenge(s.group, changed) != base_challenge:
                    return changed
            self.fail(f"no challenge-changing value found for field {field}")

        # 保管员第一阶段承诺 a、审计方承诺 u、公开承诺 C_i 任一被替换，
        # 重算挑战都必须与笔录挑战不一致。
        for field in ("a", "verifier_u", "commitment"):
            changed = with_field_changed(field)
            self.assertNotEqual(
                derive_challenge(s.group, changed), t.challenge,
                msg=f"field {field}",
            )

    def test_proof_with_wrong_share_fails(self):
        # 用一个确定不同的份额值给保管员 0 的承诺/解密做证明：
        # 离散对数不匹配，证明必须失败。(s0+1) mod q 与 s0 必不相等。
        s = self.setup
        wrong_s = (s.shares[0].s + 1) % s.group.q
        self.assertNotEqual(wrong_s, s.shares[0].s)
        u, e0 = verifier_commitment(s.group)
        bogus = build_transcript(
            s.group,
            s.case_id,
            s.ciphertext,
            Share(x=s.shares[0].x, s=wrong_s),
            s.commitments[0],
            partial_decryption(s.group, s.ciphertext, s.shares[0]),
            u,
            e0,
        )
        self.assertFalse(verify_dleq(s.group, bogus))


if __name__ == "__main__":
    unittest.main()
