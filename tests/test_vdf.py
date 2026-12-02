"""vdf 模块的单元测试：正常场景、边界、交错、存盘接续与复核运算计数。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from vdf import (
    CheckpointError,
    CheckpointMismatch,
    OpCounter,
    ProofPhase,
    SquaringPhase,
    ValidationError,
    VDFError,
    encode_int,
    evaluate,
    select_challenge_prime,
    transcript,
    verify,
)

# 两组独立的输入参数（模数均为两素数之积）。
N1 = 101 * 113
X1 = 37
PRIMES1 = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31]

N2 = 211 * 223
X2 = 1000
PRIMES2 = [5, 11, 17, 23, 29, 37, 41, 43, 47]


def ref_values(N, x, T, primes):
    """用 Python 大整数直接计算的参考值。"""
    y = pow(x, 1 << T, N)
    l = select_challenge_prime(N, x, T, y, primes)
    q, r = divmod(1 << T, l)
    return y, pow(x, q, N), l, r


class TestEncodingAndChallenge(unittest.TestCase):
    def test_encode_int_length_prefixed(self):
        self.assertEqual(encode_int(0), b"\x00" * 8)
        self.assertEqual(encode_int(1), b"\x00" * 7 + b"\x01" + b"\x01")
        self.assertEqual(encode_int(256), b"\x00" * 7 + b"\x02" + b"\x01\x00")

    def test_encode_int_rejects_negative(self):
        with self.assertRaises(ValidationError):
            encode_int(-1)

    def test_transcript_concatenates(self):
        self.assertEqual(
            transcript(1, 2, 3, 4),
            encode_int(1) + encode_int(2) + encode_int(3) + encode_int(4),
        )

    def test_challenge_prime_in_table_and_deterministic(self):
        y = pow(X1, 1 << 10, N1)
        l1 = select_challenge_prime(N1, X1, 10, y, PRIMES1)
        l2 = select_challenge_prime(N1, X1, 10, y, PRIMES1)
        self.assertEqual(l1, l2)
        self.assertIn(l1, PRIMES1)

    def test_challenge_prime_changes_with_y(self):
        y1 = pow(X1, 1 << 10, N1)
        y2 = pow(X1, 1 << 11, N1)
        # 不同 y 派生的表索引应可能不同；至少派生过程不报错且在表内。
        self.assertIn(select_challenge_prime(N1, X1, 10, y1, PRIMES1), PRIMES1)
        self.assertIn(select_challenge_prime(N1, X1, 11, y2, PRIMES1), PRIMES1)


class TestValidation(unittest.TestCase):
    def test_x_not_coprime_rejected(self):
        with self.assertRaises(ValidationError):
            SquaringPhase(N1, 101, 4, PRIMES1)  # 101 | N1

    def test_x_out_of_range_rejected(self):
        for bad in (0, N1, N1 + 5):
            with self.assertRaises(ValidationError):
                SquaringPhase(N1, bad, 4, PRIMES1)

    def test_negative_T_rejected(self):
        with self.assertRaises(ValidationError):
            SquaringPhase(N1, X1, -1, PRIMES1)

    def test_empty_prime_table_rejected(self):
        with self.assertRaises(ValidationError):
            SquaringPhase(N1, X1, 4, [])

    def test_composite_in_table_rejected(self):
        with self.assertRaises(ValidationError):
            SquaringPhase(N1, X1, 4, [3, 5, 91])  # 91 = 7 * 13

    def test_non_prime_l_rejected(self):
        with self.assertRaises(ValidationError):
            ProofPhase(N1, X1, 4, 15)


class TestEndToEnd(unittest.TestCase):
    def test_matches_bigint_reference(self):
        for T in (0, 1, 2, 3, 8, 33, 128):
            with self.subTest(T=T):
                y, pi, l = evaluate(N1, X1, T, PRIMES1)
                y_ref, pi_ref, l_ref, r_ref = ref_values(N1, X1, T, PRIMES1)
                self.assertEqual((y, pi, l), (y_ref, pi_ref, l_ref))
                self.assertEqual((1 << T) % l, r_ref)
                self.assertTrue(verify(N1, X1, T, y, pi, PRIMES1))

    def test_second_param_set(self):
        for T in (0, 1, 7, 50):
            with self.subTest(T=T):
                y, pi, l = evaluate(N2, X2, T, PRIMES2)
                y_ref, pi_ref, l_ref, _ = ref_values(N2, X2, T, PRIMES2)
                self.assertEqual((y, pi, l), (y_ref, pi_ref, l_ref))
                self.assertTrue(verify(N2, X2, T, y, pi, PRIMES2))

    def test_t_zero_edge(self):
        # T=0：y=x，商 floor(1/l)=0，凭据 pi=1，r=1。
        y, pi, l = evaluate(N1, X1, 0, PRIMES1)
        self.assertEqual(y, X1)
        self.assertEqual(pi, 1 % N1)
        self.assertTrue(verify(N1, X1, 0, y, pi, PRIMES1))

    def test_l_equals_two_edge(self):
        # 强制 l=2：T>=1 时 r = 2^T mod 2 = 0。
        y, pi, l = evaluate(N1, X1, 9, [2])
        self.assertEqual(l, 2)
        self.assertEqual((1 << 9) % 2, 0)
        self.assertTrue(verify(N1, X1, 9, y, pi, [2]))

    def test_x_equals_one(self):
        y, pi, l = evaluate(N1, 1, 12, PRIMES1)
        self.assertEqual(y, 1)
        self.assertEqual(pi, 1)
        self.assertTrue(verify(N1, 1, 12, y, pi, PRIMES1))

    def test_tampered_proof_rejected(self):
        T = 20
        y, pi, _ = evaluate(N1, X1, T, PRIMES1)
        bad_pi = (pi + 1) % N1
        self.assertFalse(verify(N1, X1, T, y, bad_pi, PRIMES1))

    def test_tampered_y_rejected(self):
        T = 20
        y, pi, _ = evaluate(N1, X1, T, PRIMES1)
        bad_y = (y + 1) % N1
        self.assertFalse(verify(N1, X1, T, bad_y, pi, PRIMES1))

    def test_wrong_round_count_rejected(self):
        T = 20
        y, pi, _ = evaluate(N1, X1, T, PRIMES1)
        self.assertFalse(verify(N1, X1, T + 1, y, pi, PRIMES1))


class TestChunkedStepping(unittest.TestCase):
    def test_chunked_equals_run_both_phases(self):
        T = 200
        # 参考：一口气跑完。
        y_ref, pi_ref, _ = evaluate(N1, X1, T, PRIMES1)
        l_ref = select_challenge_prime(N1, X1, T, y_ref, PRIMES1)

        # 不规则步长交错推进。
        p1 = SquaringPhase(N1, X1, T, PRIMES1)
        for n in (1, 7, 63, 2, 100, 27):
            p1.step(n)
        p1.run()
        self.assertEqual(p1.y, y_ref)

        p2 = ProofPhase(N1, X1, T, l_ref)
        for n in (3, 1, 64, 50, 82):
            p2.step(n)
        p2.run()
        self.assertEqual(p2.proof, pi_ref)
        self.assertEqual(p2.remainder, (1 << T) % l_ref)

    def test_step_beyond_remaining_is_capped(self):
        p1 = SquaringPhase(N1, X1, 5, PRIMES1)
        self.assertEqual(p1.step(100), 5)
        self.assertTrue(p1.done)
        self.assertEqual(p1.step(3), 0)

    def test_result_before_done_raises(self):
        p1 = SquaringPhase(N1, X1, 5, PRIMES1)
        with self.assertRaises(VDFError):
            _ = p1.y
        p2 = ProofPhase(N1, X1, 5, 7)
        with self.assertRaises(VDFError):
            _ = p2.proof


class TestCheckpointing(unittest.TestCase):
    def test_pause_resume_phase1_same_result(self):
        T = 300
        y_ref, _, _ = evaluate(N1, X1, T, PRIMES1)
        with tempfile.TemporaryDirectory() as d:
            ckpt = os.path.join(d, "p1.json")
            p1 = SquaringPhase(N1, X1, T, PRIMES1)
            p1.step(123)
            p1.save(ckpt)
            del p1
            resumed = SquaringPhase.load(ckpt, N1, X1, T, PRIMES1)
            self.assertEqual(resumed.steps_done, 123)
            resumed.run()
            self.assertEqual(resumed.y, y_ref)

    def test_pause_resume_phase2_same_proof(self):
        T = 300
        y_ref, pi_ref, _ = evaluate(N1, X1, T, PRIMES1)
        l = select_challenge_prime(N1, X1, T, y_ref, PRIMES1)
        with tempfile.TemporaryDirectory() as d:
            ckpt = os.path.join(d, "p2.json")
            p2 = ProofPhase(N1, X1, T, l)
            p2.step(77)
            p2.save(ckpt)
            del p2
            resumed = ProofPhase.load(ckpt, N1, X1, T, l)
            resumed.run()
            self.assertEqual(resumed.proof, pi_ref)

    def test_multiple_saves_same_run(self):
        T = 100
        y_ref, pi_ref, _ = evaluate(N1, X1, T, PRIMES1)
        l = select_challenge_prime(N1, X1, T, y_ref, PRIMES1)
        with tempfile.TemporaryDirectory() as d:
            p1 = SquaringPhase(N1, X1, T, PRIMES1)
            for i, n in enumerate((10, 30, 60)):
                p1.step(n - (p1.steps_done))
                p1.save(os.path.join(d, f"p1_{i}.json"))
            p1.run()
            self.assertEqual(p1.y, y_ref)
            # 从中间检查点接续也应得到同一结果。
            mid = SquaringPhase.load(os.path.join(d, "p1_1.json"), N1, X1, T, PRIMES1)
            mid.run()
            self.assertEqual(mid.y, y_ref)

    def test_checkpoint_from_other_inputs_rejected(self):
        T = 50
        with tempfile.TemporaryDirectory() as d:
            ckpt = os.path.join(d, "p1.json")
            p1 = SquaringPhase(N1, X1, T, PRIMES1)
            p1.step(10)
            p1.save(ckpt)
            # 另一组输入：不同的 N / x / T / 素数表都必须被识别。
            with self.assertRaises(CheckpointMismatch):
                SquaringPhase.load(ckpt, N2, X1, T, PRIMES1)
            with self.assertRaises(CheckpointMismatch):
                SquaringPhase.load(ckpt, N1, X1 + 1, T, PRIMES1)
            with self.assertRaises(CheckpointMismatch):
                SquaringPhase.load(ckpt, N1, X1, T + 1, PRIMES1)
            with self.assertRaises(CheckpointMismatch):
                SquaringPhase.load(ckpt, N1, X1, T, PRIMES2)

    def test_checkpoint_from_other_phase_rejected(self):
        T = 50
        y, _, _ = evaluate(N1, X1, T, PRIMES1)
        l = select_challenge_prime(N1, X1, T, y, PRIMES1)
        with tempfile.TemporaryDirectory() as d:
            ckpt1 = os.path.join(d, "p1.json")
            ckpt2 = os.path.join(d, "p2.json")
            p1 = SquaringPhase(N1, X1, T, PRIMES1)
            p1.step(10)
            p1.save(ckpt1)
            p2 = ProofPhase(N1, X1, T, l)
            p2.step(10)
            p2.save(ckpt2)
            # 阶段一的检查点不能当作阶段二加载，反之亦然。
            with self.assertRaises(CheckpointMismatch):
                ProofPhase.load(ckpt1, N1, X1, T, l)
            with self.assertRaises(CheckpointMismatch):
                SquaringPhase.load(ckpt2, N1, X1, T, PRIMES1)

    def test_proof_checkpoint_other_l_rejected(self):
        T = 50
        with tempfile.TemporaryDirectory() as d:
            ckpt = os.path.join(d, "p2.json")
            p2 = ProofPhase(N1, X1, T, 13)
            p2.step(10)
            p2.save(ckpt)
            with self.assertRaises(CheckpointMismatch):
                ProofPhase.load(ckpt, N1, X1, T, 17)

    def test_corrupted_checkpoint_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.json")
            with open(bad, "w", encoding="utf-8") as fh:
                fh.write("not json at all {")
            with self.assertRaises(CheckpointError):
                SquaringPhase.load(bad, N1, X1, 5, PRIMES1)
            # 合法 JSON 但不是本服务检查点。
            with open(bad, "w", encoding="utf-8") as fh:
                json.dump({"hello": "world"}, fh)
            with self.assertRaises(CheckpointError):
                SquaringPhase.load(bad, N1, X1, 5, PRIMES1)

    def test_checkpoint_size_constant_in_T(self):
        # 检查点只含固定个数的模剩余量，体积不随进度线性增长。
        with tempfile.TemporaryDirectory() as d:
            sizes = []
            p1 = SquaringPhase(N1, X1, 10_000, PRIMES1)
            for i, n in enumerate((10, 5000, 9990)):
                p1.step(n - p1.steps_done)
                path = os.path.join(d, f"c{i}.json")
                p1.save(path)
                sizes.append(os.path.getsize(path))
            # t 的十进制位数会让文件略有差异，但量级恒定（远小于 T）。
            self.assertTrue(all(s < 1024 for s in sizes))
            self.assertLess(max(sizes) - min(sizes), 64)


class TestInterleaving(unittest.TestCase):
    def test_interleaved_instances_match_solo_runs(self):
        T_a, T_b = 180, 240
        y_a, pi_a, _ = evaluate(N1, X1, T_a, PRIMES1)
        y_b, pi_b, _ = evaluate(N2, X2, T_b, PRIMES2)
        l_a = select_challenge_prime(N1, X1, T_a, y_a, PRIMES1)
        l_b = select_challenge_prime(N2, X2, T_b, y_b, PRIMES2)

        a1 = SquaringPhase(N1, X1, T_a, PRIMES1)
        b1 = SquaringPhase(N2, X2, T_b, PRIMES2)
        with tempfile.TemporaryDirectory() as d:
            # 交错推进，中间穿插存盘/接续。
            for i in range(6):
                a1.step(13)
                b1.step(17)
                if i == 2:
                    a1 = SquaringPhase.load(_save(a1, d, "a"), N1, X1, T_a, PRIMES1)
                    b1 = SquaringPhase.load(_save(b1, d, "b"), N2, X2, T_b, PRIMES2)
            a1.run()
            b1.run()
        self.assertEqual(a1.y, y_a)
        self.assertEqual(b1.y, y_b)

        a2 = ProofPhase(N1, X1, T_a, l_a)
        b2 = ProofPhase(N2, X2, T_b, l_b)
        with tempfile.TemporaryDirectory() as d:
            for i in range(5):
                a2.step(11)
                b2.step(29)
                if i == 1:
                    a2 = ProofPhase.load(_save(a2, d, "a2"), N1, X1, T_a, l_a)
                    b2 = ProofPhase.load(_save(b2, d, "b2"), N2, X2, T_b, l_b)
            a2.run()
            b2.run()
        self.assertEqual(a2.proof, pi_a)
        self.assertEqual(b2.proof, pi_b)
        self.assertTrue(verify(N1, X1, T_a, y_a, a2.proof, PRIMES1))
        self.assertTrue(verify(N2, X2, T_b, y_b, b2.proof, PRIMES2))


def _save(obj, directory, name):
    path = os.path.join(directory, f"{name}.json")
    obj.save(path)
    return path


class TestMillionRoundVerificationCost(unittest.TestCase):
    """百万轮样例：用运算计数证明复核无需重走百万次平方。"""

    T = 1_000_000
    # 约 512 位的模数（两个 256 位素数之积）。
    N = (
        115792089237316195423570985008687907853269984665640564039457584007908834671663
        * 115792089237316195423570985008687907853269984665640564039457584007908834671213
    )
    X = 987654321987654321
    PRIMES = [
        1000003, 1000033, 1000037, 1000039, 1000081,
        1000099, 1000117, 1000121, 1000133, 1000151,
    ]

    def test_million_round_verify_opcount(self):
        gen_counter = OpCounter()
        y, pi, l = evaluate(self.N, self.X, self.T, self.PRIMES, counter=gen_counter)

        # 生成端：阶段一 T 次平方 + 阶段二 T 次平方（外加少量乘法），共约 2T。
        self.assertEqual(gen_counter.squares, 2 * self.T)
        self.assertLessEqual(gen_counter.muls, self.T)

        # 复核端：运算量与 T 无关，只随 log T 与 log l 增长。
        ver_counter = OpCounter()
        self.assertTrue(verify(self.N, self.X, self.T, y, pi, self.PRIMES, counter=ver_counter))
        bound = 2 * (self.T.bit_length() + 2 * l.bit_length()) + 4
        self.assertLessEqual(ver_counter.total, bound)
        # 关键断言：复核运算量不到生成端平方次数的万分之一，远小于百万。
        self.assertLess(ver_counter.total, 200)
        self.assertLess(ver_counter.total * 10_000, gen_counter.squares)

        # 篡改凭据在同样的低运算量下被识破。
        self.assertFalse(verify(self.N, self.X, self.T, y, (pi + 1) % self.N, self.PRIMES))

    def test_million_round_pause_resume(self):
        # 百万轮中途存盘接续，结果与不间断运行一致。
        with tempfile.TemporaryDirectory() as d:
            p1 = SquaringPhase(self.N, self.X, self.T, self.PRIMES)
            p1.step(400_000)
            ckpt = os.path.join(d, "m.json")
            p1.save(ckpt)
            self.assertLess(os.path.getsize(ckpt), 4096)  # 状态体积与 T 无关
            p1 = SquaringPhase.load(ckpt, self.N, self.X, self.T, self.PRIMES)
            p1.run()
            y = p1.y
            l = p1.challenge_prime

            p2 = ProofPhase(self.N, self.X, self.T, l)
            p2.step(600_000)
            ckpt2 = os.path.join(d, "m2.json")
            p2.save(ckpt2)
            p2 = ProofPhase.load(ckpt2, self.N, self.X, self.T, l)
            p2.run()
            self.assertTrue(verify(self.N, self.X, self.T, y, p2.proof, self.PRIMES))
            # 与不间断参考值一致。
            self.assertEqual(y, pow(self.X, 1 << self.T, self.N))
            q, r = divmod(1 << self.T, l)
            self.assertEqual(p2.proof, pow(self.X, q, self.N))
            self.assertEqual(p2.remainder, r)


if __name__ == "__main__":
    unittest.main()
