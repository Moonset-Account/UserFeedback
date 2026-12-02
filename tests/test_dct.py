import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.dct import BLOCK, M, forward_dct, inverse_dct


class TestDCT(unittest.TestCase):
    def test_matrix_orthonormal(self):
        for i in range(BLOCK):
            for j in range(BLOCK):
                dot = sum(M[i][k] * M[j][k] for k in range(BLOCK))
                expected = 1.0 if i == j else 0.0
                self.assertAlmostEqual(dot, expected, places=14)

    def test_dc_of_constant_block(self):
        block = [[128.0] * BLOCK for _ in range(BLOCK)]
        coeffs = forward_dct(block)
        # 归一化 DCT：F[0,0] = sum 128*(1/sqrt8) = 128*64/sqrt8 = 1024
        self.assertAlmostEqual(coeffs[0][0], 1024.0, places=10)
        for u in range(BLOCK):
            for v in range(BLOCK):
                if u != 0 or v != 0:
                    self.assertAlmostEqual(coeffs[u][v], 0.0, places=10)

    def test_inverse_recovers_input(self):
        block = [
            [float((x * 31 + y * 17 + (x ^ y) * 5) % 256) for x in range(BLOCK)]
            for y in range(BLOCK)
        ]
        rec = inverse_dct(forward_dct(block))
        for y in range(BLOCK):
            for x in range(BLOCK):
                self.assertAlmostEqual(rec[y][x], block[y][x], places=10)

    def test_rejects_non_8x8(self):
        with self.assertRaises(ValueError):
            forward_dct([[1.0] * 7 for _ in range(8)])
        with self.assertRaises(ValueError):
            inverse_dct([[1.0] * 8 for _ in range(7)])


if __name__ == "__main__":
    unittest.main()
