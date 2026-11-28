"""GF(256, 0x11d) 域运算测试。

参考实现使用独立的“俄罗斯农民乘法”逐位推导，与被测的查表实现互相印证。
"""

import unittest

import _bootstrap  # noqa: F401  隔离模式下的路径引导
from stripe_repair.gf256 import (
    FIELD_POLYNOMIAL,
    GENERATOR,
    gf256_add,
    gf256_div,
    gf256_inv,
    gf256_mul,
)


def reference_mul(a: int, b: int) -> int:
    """独立参考实现：移位 + 0x11d 归约。"""
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        high = a & 0x80
        a = (a << 1) & 0xFF
        if high:
            a ^= FIELD_POLYNOMIAL & 0xFF
        b >>= 1
    return result


class GF256Test(unittest.TestCase):
    def test_field_constants(self):
        self.assertEqual(FIELD_POLYNOMIAL, 0x11D)
        self.assertEqual(GENERATOR, 0x02)

    def test_known_vectors(self):
        # 0x11d 域的基础向量（区别于 AES 的 0x11b 域）。
        self.assertEqual(gf256_mul(0x02, 0x80), 0x1D)  # 最高位溢出后异或低 8 位
        self.assertEqual(gf256_mul(0x02, 0x01), 0x02)
        self.assertEqual(gf256_mul(0x00, 0xAB), 0x00)
        self.assertEqual(gf256_mul(0xAB, 0x01), 0xAB)
        # 逆元自洽性：inv(0x53) 与 0x53 相乘必须为 1。
        inv_53 = gf256_inv(0x53)
        self.assertEqual(gf256_mul(0x53, inv_53), 0x01)
        self.assertEqual(gf256_mul(0x87, gf256_inv(0x87)), 0x01)

    def test_mul_matches_reference_for_all_pairs(self):
        for a in range(256):
            for b in range(256):
                self.assertEqual(
                    gf256_mul(a, b),
                    reference_mul(a, b),
                    f"乘法不一致：{a} * {b}",
                )

    def test_add_is_xor(self):
        for a in range(256):
            for b in (0, 1, 0x55, 0xAA, 0xFF):
                self.assertEqual(gf256_add(a, b), a ^ b)
        # 特征为 2：a + a = 0。
        for a in range(256):
            self.assertEqual(gf256_add(a, a), 0)

    def test_generator_is_primitive(self):
        seen = set()
        value = 1
        for _ in range(255):
            seen.add(value)
            value = gf256_mul(value, GENERATOR)
        self.assertEqual(seen, set(range(1, 256)))
        self.assertEqual(value, 1)

    def test_inverse_roundtrip(self):
        for a in range(1, 256):
            self.assertEqual(gf256_mul(a, gf256_inv(a)), 1)
        with self.assertRaises(ZeroDivisionError):
            gf256_inv(0)

    def test_div(self):
        self.assertEqual(gf256_div(0, 7), 0)
        for a in range(256):
            for b in range(1, 256):
                q = gf256_div(a, b)
                self.assertEqual(gf256_mul(q, b), a)
        with self.assertRaises(ZeroDivisionError):
            gf256_div(1, 0)


if __name__ == "__main__":
    unittest.main()
