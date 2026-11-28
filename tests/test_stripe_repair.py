"""条带构建、校验与修复测试（本地合成数据，无外部依赖）。"""

import random
import unittest

import _bootstrap  # noqa: F401  隔离模式下的路径引导
from stripe_repair import RepairStatus, Stripe, StripeError


def random_data(n: int, length: int, seed: int) -> list:
    rng = random.Random(seed)
    return [bytes(rng.randrange(256) for _ in range(length)) for _ in range(n)]


def mutate(data: bytes, positions, value=0x00) -> bytes:
    out = bytearray(data)
    for pos in positions:
        out[pos] ^= value if value else (0x01 if out[pos] != 0x01 else 0x02)
    return bytes(out)


class StripeBuildTest(unittest.TestCase):
    def test_parity_matches_definition(self):
        from stripe_repair.gf256 import gf256_mul

        data = random_data(4, 64, seed=100)
        stripe = Stripe.for_data(data)
        coeffs = stripe.gf_coefficients
        p, q = stripe.chunks[4], stripe.chunks[5]
        for col in range(64):
            xor_all = 0
            weighted = 0
            for i, piece in enumerate(data):
                xor_all ^= piece[col]
                weighted ^= gf256_mul(piece[col], coeffs[i])
            self.assertEqual(q[col], weighted)
            self.assertEqual(p[col], xor_all ^ q[col])
        self.assertTrue(stripe.verify())

    def test_default_coefficients_avoid_one(self):
        for n in range(1, 13):
            stripe = Stripe.for_data(random_data(n, 4, seed=n))
            self.assertEqual(stripe.gf_coefficients, tuple(range(2, n + 2)))
            self.assertTrue(stripe.verify())

    def test_invalid_construction(self):
        with self.assertRaises(StripeError):
            Stripe.for_data([])
        with self.assertRaises(StripeError):
            Stripe.for_data(random_data(13, 4, seed=1))
        with self.assertRaises(StripeError):
            Stripe.for_data([b"ab", b"abc"])
        stripe = Stripe.for_data(random_data(3, 4, seed=2))
        with self.assertRaises(StripeError):
            Stripe([b"0000"] * 15)  # 13 数据片 + P、Q，超出 12 数据片上限
        with self.assertRaises(StripeError):
            Stripe([None] * 5)  # 全部缺失
        bad = list(stripe.chunks)
        bad[0] = b"abcdef"  # 长度不一致
        with self.assertRaises(StripeError):
            Stripe(bad)
        with self.assertRaises(StripeError):
            Stripe(list(stripe.chunks)[:2])  # 少于 3 片（无 P、Q）
        with self.assertRaises(StripeError):
            Stripe(list(stripe.chunks), gf_coefficients=[2, 3, 2])  # 系数重复
        with self.assertRaises(StripeError):
            Stripe(list(stripe.chunks), gf_coefficients=[2, 0, 4])  # 系数为 0
        with self.assertRaises(StripeError):
            Stripe(
                list(stripe.chunks), gf_coefficients=[2, 3, 256]
            )  # 系数越界


class MissingRepairTest(unittest.TestCase):
    def test_healthy_stripe(self):
        stripe = Stripe.for_data(random_data(5, 32, seed=7))
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.HEALTHY)
        self.assertEqual(result.repaired_slots, ())
        self.assertTrue(stripe.verify())

    def test_single_missing_exhaustive(self):
        for n in range(1, 13):
            original = Stripe.for_data(random_data(n, 37, seed=1000 + n))
            for missing in range(n + 2):
                pieces = list(original.chunks)
                pieces[missing] = None
                stripe = Stripe(pieces, original.gf_coefficients)
                result = stripe.repair()
                self.assertEqual(result.status, RepairStatus.REPAIRED)
                self.assertEqual(result.repaired_slots, (missing,))
                self.assertEqual(stripe.chunks, original.chunks)
                self.assertTrue(stripe.verify())

    def test_two_missing_exhaustive_small_stripes(self):
        for n in (1, 2, 3, 4):
            original = Stripe.for_data(random_data(n, 41, seed=2000 + n))
            for i in range(n + 2):
                for j in range(i + 1, n + 2):
                    pieces = list(original.chunks)
                    pieces[i] = None
                    pieces[j] = None
                    stripe = Stripe(pieces, original.gf_coefficients)
                    result = stripe.repair()
                    self.assertEqual(result.status, RepairStatus.REPAIRED)
                    self.assertEqual(set(result.repaired_slots), {i, j})
                    self.assertEqual(stripe.chunks, original.chunks)
                    self.assertTrue(stripe.verify())

    def test_two_missing_sampled_large_stripes(self):
        rng = random.Random(4242)
        for n in (6, 8, 10, 12):
            original = Stripe.for_data(random_data(n, 50, seed=3000 + n))
            pairs = rng.sample(
                [(i, j) for i in range(n + 2) for j in range(i + 1, n + 2)],
                k=12,
            )
            for i, j in pairs:
                pieces = list(original.chunks)
                pieces[i] = None
                pieces[j] = None
                stripe = Stripe(pieces, original.gf_coefficients)
                result = stripe.repair()
                self.assertEqual(result.status, RepairStatus.REPAIRED)
                self.assertEqual(stripe.chunks, original.chunks)

    def test_one_missing_with_suspected_additional_bad(self):
        original = Stripe.for_data(random_data(4, 32, seed=9))
        for missing in range(6):
            pieces = list(original.chunks)
            pieces[missing] = None
            stripe = Stripe(pieces, original.gf_coefficients)
            snapshot = stripe.chunks
            result = stripe.repair(suspect_additional_bad=True)
            self.assertEqual(result.status, RepairStatus.INSUFFICIENT_EVIDENCE)
            self.assertEqual(result.repaired_slots, ())
            # 原条带逐字节保留，缺片仍是缺片。
            self.assertEqual(stripe.chunks, snapshot)
            self.assertIsNone(stripe.chunks[missing])

    def test_one_missing_plus_actual_corruption_conflicts(self):
        # 缺 D0，同时另一处数据片被改：两份方程的恢复值必须打架。
        original = Stripe.for_data(random_data(4, 32, seed=11))
        pieces = list(original.chunks)
        pieces[0] = None
        pieces[2] = mutate(pieces[2], [3, 7, 15])
        stripe = Stripe(pieces, original.gf_coefficients)
        snapshot = stripe.chunks
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.CONFLICT)
        self.assertEqual(stripe.chunks, snapshot)
        self.assertIsNone(stripe.chunks[0])

    def test_missing_p_with_corrupt_data_conflicts(self):
        original = Stripe.for_data(random_data(3, 24, seed=12))
        pieces = list(original.chunks)
        pieces[3] = None  # P 缺失
        pieces[1] = mutate(pieces[1], [0, 10])
        stripe = Stripe(pieces, original.gf_coefficients)
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.CONFLICT)
        self.assertIsNone(stripe.chunks[3])

    def test_more_than_two_missing_raises(self):
        original = Stripe.for_data(random_data(4, 8, seed=13))
        pieces = list(original.chunks)
        pieces[0] = None
        pieces[1] = None
        pieces[4] = None
        stripe = Stripe(pieces, original.gf_coefficients)
        with self.assertRaises(StripeError):
            stripe.repair()


class CorruptionRepairTest(unittest.TestCase):
    def test_single_corruption_every_slot(self):
        for n in (2, 5, 12):
            original = Stripe.for_data(random_data(n, 48, seed=4000 + n))
            for slot in range(n + 2):
                pieces = list(original.chunks)
                pieces[slot] = mutate(pieces[slot], [0, 11, 23, 47], value=0x5A)
                stripe = Stripe(pieces, original.gf_coefficients)
                result = stripe.repair()
                self.assertEqual(result.status, RepairStatus.REPAIRED)
                self.assertEqual(result.repaired_slots, (slot,))
                self.assertEqual(stripe.chunks, original.chunks)
                self.assertTrue(stripe.verify())

    def test_corruption_at_final_column(self):
        original = Stripe.for_data(random_data(4, 16, seed=14))
        pieces = list(original.chunks)
        pieces[2] = mutate(pieces[2], [15])
        stripe = Stripe(pieces, original.gf_coefficients)
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.REPAIRED)
        self.assertEqual(stripe.chunks, original.chunks)

    def test_cross_column_double_corruption_is_conflict(self):
        # 两个不同的片在互不重叠的列上各坏一处 -> 各列投票不同槽位。
        original = Stripe.for_data(random_data(4, 32, seed=15))
        pieces = list(original.chunks)
        pieces[0] = mutate(pieces[0], [1, 2])
        pieces[1] = mutate(pieces[1], [10, 11])
        stripe = Stripe(pieces, original.gf_coefficients)
        snapshot = stripe.chunks
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.CONFLICT)
        self.assertIn("不同字节列", result.reason)
        # 原条带逐字节保留。
        self.assertEqual(stripe.chunks, snapshot)

    def test_unmatched_syndrome_is_conflict(self):
        # 同列改动两个片，枚举误差向量直到综合征比值不属于任何单片模式。
        from stripe_repair.gf256 import gf256_mul

        original = Stripe.for_data(random_data(4, 16, seed=16))
        coeffs = original.gf_coefficients
        valid_ratios = {0, 1, *coeffs}
        c0, c1 = coeffs[0], coeffs[1]
        chosen = None
        for e0 in range(1, 256):
            for e1 in range(1, 256):
                s1 = e0 ^ e1
                s2 = gf256_mul(c0, e0) ^ gf256_mul(c1, e1)
                if s1 == 0 or s2 == 0:
                    continue
                from stripe_repair.gf256 import gf256_div

                if gf256_div(s2, s1) not in valid_ratios:
                    chosen = (e0, e1)
                    break
            if chosen:
                break
        self.assertIsNotNone(chosen, "应当能枚举到不匹配任何单片模式的综合征")
        e0, e1 = chosen
        pieces = list(original.chunks)
        pieces[0] = pieces[0][:5] + bytes([pieces[0][5] ^ e0]) + pieces[0][6:]
        pieces[1] = pieces[1][:5] + bytes([pieces[1][5] ^ e1]) + pieces[1][6:]
        stripe = Stripe(pieces, coeffs)
        snapshot = stripe.chunks
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.CONFLICT)
        self.assertIn("综合征", result.reason)
        self.assertEqual(stripe.chunks, snapshot)

    def test_syndrome_ratio_locator_mapping(self):
        from stripe_repair.gf256 import gf256_div, gf256_mul

        original = Stripe.for_data(random_data(4, 8, seed=17))
        stripe = Stripe(list(original.chunks), original.gf_coefficients)
        for s2 in range(1, 256):
            slot = stripe._locate_single_corruption(0x01, s2)
            if s2 == 1:
                self.assertEqual(slot, stripe.q_slot)
            elif s2 in stripe.gf_coefficients:
                self.assertEqual(slot, stripe.gf_coefficients.index(s2))
            else:
                self.assertIsNone(slot)
        self.assertEqual(stripe._locate_single_corruption(0x01, 0x00), stripe.p_slot)
        self.assertIsNone(stripe._locate_single_corruption(0x00, 0x05))
        # 比值定义自洽：s2 / s1 = s2（s1=1 时），乘回去等于原数。
        for e in range(1, 256):
            slot = stripe._locate_single_corruption(e, gf256_mul(e, 3))
            self.assertEqual(slot, stripe.gf_coefficients.index(3))
            self.assertEqual(gf256_div(gf256_mul(e, 3), e), 3)


class EdgeAndFuzzTest(unittest.TestCase):
    def test_zero_length_chunks(self):
        original = Stripe.for_data([b"", b"", b""])
        self.assertEqual(original.length, 0)
        self.assertTrue(original.verify())
        pieces = list(original.chunks)
        pieces[0] = None
        pieces[4] = None
        stripe = Stripe(pieces, original.gf_coefficients)
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.REPAIRED)
        self.assertEqual(stripe.chunks, original.chunks)

    def test_single_data_chunk(self):
        original = Stripe.for_data([bytes(range(256))])
        # n=1 时 D0、P、Q 三槽。
        self.assertEqual(original.n_data, 1)
        for i in range(3):
            for j in range(i + 1, 3):
                pieces = list(original.chunks)
                pieces[i] = pieces[j] = None
                stripe = Stripe(pieces, original.gf_coefficients)
                result = stripe.repair()
                self.assertEqual(result.status, RepairStatus.REPAIRED)
                self.assertEqual(stripe.chunks, original.chunks)

    def test_max_twelve_data_chunks(self):
        original = Stripe.for_data(random_data(12, 20, seed=18))
        self.assertEqual(len(original.chunks), 14)
        pieces = list(original.chunks)
        pieces[0] = None
        pieces[13] = None  # D0 与 Q 同时缺失
        stripe = Stripe(pieces, original.gf_coefficients)
        result = stripe.repair()
        self.assertEqual(result.status, RepairStatus.REPAIRED)
        self.assertEqual(stripe.chunks, original.chunks)

    def test_custom_coefficients_roundtrip(self):
        coeffs = [5, 17, 42, 99, 128, 255]
        original = Stripe.for_data(random_data(6, 33, seed=19), coeffs)
        self.assertTrue(original.verify())
        rng = random.Random(20)
        for _ in range(20):
            i, j = sorted(rng.sample(range(8), 2))
            pieces = list(original.chunks)
            pieces[i] = pieces[j] = None
            stripe = Stripe(pieces, coeffs)
            result = stripe.repair()
            self.assertEqual(result.status, RepairStatus.REPAIRED)
            self.assertEqual(stripe.chunks, original.chunks)

    def test_coefficient_one_is_singular_with_q_missing(self):
        # 系数 1 与 Q 的 GF 系数相同：D0、Q 同缺时矩阵奇异，明确报错且原样保留。
        original = Stripe.for_data(random_data(3, 8, seed=21), [1, 2, 3])
        pieces = list(original.chunks)
        pieces[0] = None
        pieces[4] = None  # Q
        stripe = Stripe(pieces, [1, 2, 3])
        with self.assertRaises(StripeError):
            stripe.repair()
        self.assertIsNone(stripe.chunks[0])
        self.assertIsNone(stripe.chunks[4])

    def test_repair_uses_copy_and_single_swap(self):
        # 失败路径不允许任何在位片被改动。
        original = Stripe.for_data(random_data(4, 32, seed=22))
        pieces = list(original.chunks)
        pieces[0] = mutate(pieces[0], [1, 2])
        pieces[1] = mutate(pieces[1], [10, 11])
        stripe = Stripe(pieces, original.gf_coefficients)
        before = stripe.chunks
        stripe.repair()
        self.assertEqual(stripe.chunks, before)

    def test_fuzz_missing_and_corruption(self):
        rng = random.Random(20261129)
        for round_index in range(60):
            n = rng.randint(1, 12)
            length = rng.randint(1, 64)
            original = Stripe.for_data(random_data(n, length, seed=5000 + round_index))
            slots = list(range(n + 2))
            rng.shuffle(slots)
            mode = rng.choice(("one_missing", "two_missing", "one_corrupt", "healthy"))
            pieces = list(original.chunks)

            if mode == "one_missing":
                pieces[slots[0]] = None
            elif mode == "two_missing":
                pieces[slots[0]] = None
                pieces[slots[1]] = None
            elif mode == "one_corrupt":
                target = slots[0]
                positions = rng.sample(range(length), k=max(1, length // 4))
                pieces[target] = mutate(pieces[target], positions)

            stripe = Stripe(pieces, original.gf_coefficients)
            result = stripe.repair()
            if mode == "healthy":
                self.assertEqual(result.status, RepairStatus.HEALTHY)
            else:
                self.assertEqual(result.status, RepairStatus.REPAIRED)
            self.assertEqual(stripe.chunks, original.chunks)
            self.assertTrue(stripe.verify())

    def test_fuzz_conflicts_leave_stripe_untouched(self):
        rng = random.Random(98765)
        for round_index in range(30):
            n = rng.randint(2, 8)
            length = rng.randint(4, 40)
            original = Stripe.for_data(random_data(n, length, seed=6000 + round_index))
            pieces = list(original.chunks)
            # 两片在不相交列上损坏，保证跨列投票冲突。
            a, b = rng.sample(range(n + 2), 2)
            cols_a = rng.sample(range(length), k=2)
            remaining = [c for c in range(length) if c not in cols_a]
            cols_b = rng.sample(remaining, k=2)
            pieces[a] = mutate(pieces[a], cols_a)
            pieces[b] = mutate(pieces[b], cols_b)
            stripe = Stripe(pieces, original.gf_coefficients)
            snapshot = stripe.chunks
            result = stripe.repair()
            self.assertEqual(result.status, RepairStatus.CONFLICT)
            self.assertEqual(stripe.chunks, snapshot)


if __name__ == "__main__":
    unittest.main()
