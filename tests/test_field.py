"""素数判定、模逆与高斯消元的单元测试。"""

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.field import is_prime, matrix_rank, modinv, rref, solve_linear


class TestPrimality(unittest.TestCase):
    def test_small_primes(self):
        for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 97, 101, 257, 65537):
            self.assertTrue(is_prime(p), f"{p} 应判定为素数")

    def test_composites_and_invalid(self):
        composites = (0, 1, -7, 4, 9, 15, 25, 49, 100, 1_000_000, 1_000_002)
        for n in composites:
            self.assertFalse(is_prime(n), f"{n} 应判定为非素数")

    def test_large_known_prime_and_composite(self):
        # 2^61-1 是著名梅森素数；2^61+1 因 61 为奇数可被 3 整除
        self.assertTrue(is_prime((1 << 61) - 1))
        self.assertFalse(is_prime((1 << 61) + 1))
        # 布尔值不是合法素数输入
        with self.assertRaises(TypeError):
            is_prime(True)


class TestModInv(unittest.TestCase):
    def test_inverse_matches_product_one(self):
        for p in (2, 3, 7, 101):
            for a in range(1, p):
                inv = modinv(a, p)
                self.assertEqual((a * inv) % p, 1)

    def test_inverse_zero_raises(self):
        with self.assertRaises(ZeroDivisionError):
            modinv(0, 101)


class TestRrefAndSolve(unittest.TestCase):
    def test_rref_identity(self):
        mat = [[1, 2], [3, 4]]
        rows, pivots, pivot_row = rref(mat, 7)  # det = -2 ≡ 5 可逆
        self.assertEqual(pivots, [0, 1])
        self.assertEqual(rows[0], [1, 0])
        self.assertEqual(rows[1], [0, 1])
        self.assertEqual(matrix_rank(mat, 7), 2)

    def test_solve_vandermonde_pair(self):
        # 解 c0*[1,1] + c1*[1,2] = [1,0] (mod 101) => c=(2,100)
        coeffs = [[1, 1], [1, 2]]  # A^T：两行方程对应两个坐标
        ok, x = solve_linear(coeffs, [1, 0], 101, n_vars=2)
        self.assertTrue(ok)
        self.assertEqual(tuple(x), (2, 100))

    def test_inconsistent_system(self):
        # 0*c = 1 矛盾：系数全 0，右端 1
        ok, x = solve_linear([[0, 0], [0, 0]], [1, 2], 101, n_vars=2)
        self.assertFalse(ok)
        self.assertIsNone(x)

    def test_underdetermined_has_canonical_solution(self):
        # c0 + c1 = 1，两个未知量一个方程；自由变量取 0 => c0=1, c1=0
        ok, x = solve_linear([[1, 1]], [1], 101)
        self.assertTrue(ok)
        self.assertEqual(x, [1, 0])
        # 回代正确即可，解不唯一时规范特解自由变量为 0
        self.assertEqual((x[0] + x[1]) % 101, 1)

    def test_empty_coefficient_matrix(self):
        # 没有方程（例如空集合见证的余变量系统）
        ok, x = solve_linear([], [], 101, n_vars=1)
        self.assertTrue(ok)
        self.assertEqual(x, [0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
