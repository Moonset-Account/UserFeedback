"""哈希编码与 Shamir 份额/插值测试。"""

import context  # noqa: F401
import unittest

from harness import make_group

from threshold_unseal import deal_shares, hash_to_scalar, lagrange_coefficient


class TestHashEncoding(unittest.TestCase):
    def setUp(self):
        self.group = make_group()

    def test_output_in_scalar_field(self):
        for args in [(), (1,), ("a", 1, b"b")]:
            h = hash_to_scalar(self.group.q, *args)
            self.assertTrue(0 <= h < self.group.q)

    def test_deterministic(self):
        self.assertEqual(
            hash_to_scalar(self.group.q, "CASE", 5, b"x"),
            hash_to_scalar(self.group.q, "CASE", 5, b"x"),
        )

    def test_order_sensitive(self):
        q = self.group.q
        self.assertNotEqual(
            hash_to_scalar(q, 1, 2),
            hash_to_scalar(q, 2, 1),
        )

    def test_length_prefix_removes_concatenation_ambiguity(self):
        q = self.group.q
        # ("ab", "c") 与 ("a", "bc") 在朴素拼接下碰撞，长度前缀下不碰撞。
        self.assertNotEqual(
            hash_to_scalar(q, "ab", "c"),
            hash_to_scalar(q, "a", "bc"),
        )

    def test_unicode_case_id_supported(self):
        h1 = hash_to_scalar(self.group.q, "案件-阿尔法")
        h2 = hash_to_scalar(self.group.q, "案件-阿尔法")
        self.assertEqual(h1, h2)


class TestShamirSharing(unittest.TestCase):
    def setUp(self):
        self.group = make_group()

    def test_threshold_subsets_recover_same_secret(self):
        secret, shares, commitments = deal_shares(self.group, 3, [1, 2, 3, 4, 5])
        xs = [share.x for share in shares]
        # 任意 3 个份额在零点插值都得到同一 f(0)。
        for subset in ([0, 1, 2], [0, 3, 4], [2, 3, 4], [1, 2, 4]):
            used_xs = [xs[i] for i in subset]
            acc = 0
            for i in subset:
                lam = lagrange_coefficient(self.group, shares[i].x, used_xs)
                acc = (acc + lam * shares[i].s) % self.group.q
            self.assertEqual(acc, secret)

    def test_below_threshold_does_not_pin_secret(self):
        # t=3 时只有两个份额：对任意候选秘密 c，都能构造一条二次多项式，
        # 使其常数项为 c 且经过这两个份额点。因此两个份额与任意候选秘密
        # 都相容，在信息论意义上无法确定 f(0)（Shamir 完美保密）。
        q = self.group.q
        secret = 7
        _, shares, _ = deal_shares(self.group, 3, [1, 2, 3], secret=secret)
        x1, s1 = shares[0].x, shares[0].s
        x2, s2 = shares[1].x, shares[1].s

        for candidate in (0, 1, 7, q - 1, (secret + 13) % q):
            # 求 f(X) = candidate + a1 X + a2 X^2 经过 (x1,s1),(x2,s2)。
            # 两式相减消去常数项，解关于 (a1,a2) 的线性方程组。
            d1 = (s1 - candidate) % q
            d2 = (s2 - candidate) % q
            # [x1 x1^2; x2 x2^2] (a1,a2)^T = (d1,d2)
            det = (x1 * x2 * x2 - x2 * x1 * x1) % q
            self.assertNotEqual(det, 0)  # x1 != x2 且非零 => 可逆
            inv_det = pow(det, q - 2, q)
            a1 = ((d1 * x2 * x2 - d2 * x1 * x1) * inv_det) % q
            a2 = ((x1 * d2 - x2 * d1) * inv_det) % q
            # 校验补出的多项式同时经过两个已知份额点。
            self.assertEqual(
                (candidate + a1 * x1 + a2 * x1 * x1) % q, s1
            )
            self.assertEqual(
                (candidate + a1 * x2 + a2 * x2 * x2) % q, s2
            )

    def test_commitments_match_shares(self):
        _, shares, commitments = deal_shares(self.group, 2, [1, 2, 3])
        g, p = self.group.g, self.group.p
        for share, commitment in zip(shares, commitments):
            self.assertEqual(pow(g, share.s, p), commitment)
            self.assertTrue(self.group.in_subgroup(commitment))
            # 承诺为单位元当且仅当份额值为 0（g 阶为素数 q，0 <= s < q）；
            # 份额值允许为 0，故两种情形都必须与承诺自洽。
            if share.s == 0:
                self.assertEqual(commitment, 1)
            else:
                self.assertNotEqual(commitment, 1)

    def test_fixed_secret_is_respected(self):
        secret, _, _ = deal_shares(self.group, 3, [1, 2, 3], secret=42)
        self.assertEqual(secret, 42)

    def test_duplicate_coordinates_rejected(self):
        with self.assertRaises(ValueError):
            deal_shares(self.group, 2, [1, 1, 2])

    def test_zero_coordinate_rejected(self):
        with self.assertRaises(ValueError):
            deal_shares(self.group, 2, [0, 1])

    def test_threshold_bounds(self):
        with self.assertRaises(ValueError):
            deal_shares(self.group, 0, [1, 2])
        with self.assertRaises(ValueError):
            deal_shares(self.group, 4, [1, 2])

    def test_lagrange_coefficient_requires_distinct_xs(self):
        with self.assertRaises(ValueError):
            lagrange_coefficient(self.group, 1, [1, 1])
        with self.assertRaises(ValueError):
            lagrange_coefficient(self.group, 1, [0, 1])

    def test_one_of_one_threshold(self):
        secret, shares, _ = deal_shares(self.group, 1, [1])
        lam = lagrange_coefficient(self.group, 1, [1])
        self.assertEqual(lam, 1)
        self.assertEqual((lam * shares[0].s) % self.group.q, secret)


if __name__ == "__main__":
    unittest.main()
