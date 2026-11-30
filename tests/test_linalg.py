"""有限域线性代数基础测试。"""

import unittest

from cleanroom_gate import field
from cleanroom_gate.linalg import (
    affine_solution,
    augment,
    in_rowspace,
    is_consistent,
    rank,
    rref,
)


class FieldTest(unittest.TestCase):
    def test_mod_arithmetic(self):
        self.assertEqual(field.mod(-1, 5), 4)
        self.assertEqual(field.add(3, 4, 5), 2)
        self.assertEqual(field.sub(0, 1, 5), 4)
        self.assertEqual(field.mul(2, 3, 5), 1)

    def test_inv_fermat(self):
        for p in (2, 3, 5, 7, 11):
            for a in range(1, p):
                self.assertEqual(field.mul(a, field.inv(a, p), p), 1)
        with self.assertRaises(ZeroDivisionError):
            field.inv(0, 5)

    def test_is_prime(self):
        primes = {2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31}
        for n in range(2, 32):
            self.assertEqual(field.is_prime(n), n in primes)
        self.assertFalse(field.is_prime(1))
        self.assertFalse(field.is_prime(0))
        self.assertFalse(field.is_prime(-3))


class RrefRankTest(unittest.TestCase):
    def test_identity(self):
        a = [[1, 0], [0, 1]]
        r, pivots = rref(a, 5)
        self.assertEqual(r, [[1, 0], [0, 1]])
        self.assertEqual(pivots, [0, 1])
        self.assertEqual(rank(a, 5), 2)

    def test_dependent_rows_mod_p(self):
        # 第二行 = 2 * 第一行 (mod 5)
        a = [[1, 2, 3], [2, 4, 6]]
        r, pivots = rref(a, 5)
        nonzero = [row for row in r if any(row)]
        self.assertEqual(len(nonzero), 1)
        self.assertEqual(pivots, [0])
        self.assertEqual(nonzero[0][0], 1)
        self.assertEqual(rank(a, 5), 1)

    def test_pivot_needs_inverse(self):
        # 主元为 2 (mod 5)，需要乘逆元 3 归一
        a = [[2, 1], [1, 1]]
        r, pivots = rref(a, 5)
        self.assertEqual(pivots, [0, 1])
        self.assertEqual(r, [[1, 0], [0, 1]])

    def test_empty_and_zero(self):
        self.assertEqual(rref([], 5), ([], []))
        self.assertEqual(rank([[0, 0], [0, 0]], 5), 0)

    def test_input_not_mutated(self):
        a = [[2, 1], [1, 1]]
        snapshot = [row[:] for row in a]
        rref(a, 5)
        self.assertEqual(a, snapshot)


class ConsistencyTest(unittest.TestCase):
    def test_consistent_simple(self):
        self.assertTrue(is_consistent([[1, 1]], [3], 5))

    def test_zero_equals_nonzero(self):
        # 0*x = 1 矛盾
        self.assertFalse(is_consistent([[0, 0]], [1], 5))

    def test_contradiction_after_elimination(self):
        # x + y = 1；x + y = 2 (mod 5) -> 矛盾
        a = [[1, 1], [1, 1]]
        self.assertFalse(is_consistent(a, [1, 2], 5))

    def test_augment_layout(self):
        aug = augment([[1, 2]], [3], 5)
        self.assertEqual(aug, [[1, 2, 3]])


class AffineSolutionTest(unittest.TestCase):
    def test_unique_solution(self):
        # x + y = 3；x - y = 1 (mod 5) -> x=2, y=1
        x0, basis = affine_solution([[1, 1], [1, -1]], [3, 1], 5)
        self.assertEqual(basis, [])
        self.assertEqual(x0, [2, 1])

    def test_underdetermined_one_free(self):
        # x + y = 1 (mod 5)：1 个自由变量
        x0, basis = affine_solution([[1, 1]], [1], 5)
        self.assertEqual(len(basis), 1)
        z = basis[0]
        self.assertEqual((z[0] + z[1]) % 5, 0)
        self.assertEqual((x0[0] + x0[1]) % 5, 1)
        # 特解 + 任意倍数基向量都满足方程
        for t in range(5):
            x = [(x0[j] + t * z[j]) % 5 for j in range(2)]
            self.assertEqual((x[0] + x[1]) % 5, 1)

    def test_no_variables(self):
        x0, basis = affine_solution([], [], 5, n_vars=0)
        self.assertEqual(x0, [])
        self.assertEqual(basis, [])
        with self.assertRaises(ValueError):
            affine_solution([[]], [1], 5)
        with self.assertRaises(ValueError):
            affine_solution([], [], 5)

    def test_empty_view_full_nullspace(self):
        # 无方程视图：n 个自由变量，零空间基为标准基
        x0, basis = affine_solution([], [], 5, n_vars=3)
        self.assertEqual(x0, [0, 0, 0])
        self.assertEqual(basis, [[1, 0, 0], [0, 1, 0], [0, 0, 1]])

    def test_inconsistent_raises(self):
        with self.assertRaises(ValueError):
            affine_solution([[1, 1], [1, 1]], [1, 2], 5)

    def test_mod2_affine(self):
        # F2：x + y = 1
        x0, basis = affine_solution([[1, 1]], [1], 2)
        self.assertEqual((x0[0] + x0[1]) % 2, 1)
        self.assertEqual(len(basis), 1)


class RowSpaceTest(unittest.TestCase):
    def test_basic_membership(self):
        a = [[1, 1, 0], [0, 1, 1]]
        # (1,0,-1) = 行1 - 行2
        self.assertTrue(in_rowspace([1, 0, -1], a, 5))
        # 单位向量不在行空间
        self.assertFalse(in_rowspace([1, 0, 0], a, 5))

    def test_zero_vector_always_in(self):
        self.assertTrue(in_rowspace([0, 0], [], 5))
        self.assertTrue(in_rowspace([0, 0], [[1, 1]], 5))

    def test_empty_matrix_nonzero_vec(self):
        self.assertFalse(in_rowspace([1, 0], [], 5))

    def test_rowspace_matches_nullspace_duality(self):
        # v 在 row(A) 中 <=> v 与 null(A) 中每个向量正交；用独立实现交叉验证
        import itertools

        p = 3
        a = [[1, 2, 0], [0, 1, 1]]
        _, basis = affine_solution(a, [0, 0], p)
        for vec_tuple in itertools.product(range(p), repeat=3):
            vec = list(vec_tuple)
            expected = all(sum(vec[j] * z[j] for j in range(3)) % p == 0 for z in basis)
            self.assertEqual(in_rowspace(vec, a, p), expected, vec)


if __name__ == "__main__":
    unittest.main()
