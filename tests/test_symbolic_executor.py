"""符号系数运算与具体执行器的一致性、旋转约定与掩码/加法测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ringplanner.executor import (  # noqa: E402
    add_vectors,
    mask_vector,
    rotate_vector,
    verify_plaintext,
)
from ringplanner.model import spec_from_dict  # noqa: E402
from ringplanner.symbolic import SymVec, run_symbolic  # noqa: E402


class TestRotationConvention(unittest.TestCase):
    def test_positive_shift_moves_value_to_higher_slot(self):
        # 约定：v[j] 移动到 (j+shift) mod n；out[i] = v[(i-shift) mod n]
        v = [10, 20, 30, 40]
        self.assertEqual(rotate_vector(v, 1), [40, 10, 20, 30])
        self.assertEqual(rotate_vector(v, 2), [30, 40, 10, 20])
        self.assertEqual(rotate_vector(v, -1), [20, 30, 40, 10])
        self.assertEqual(rotate_vector(v, 4), v)  # 模环恒等

    def test_symbolic_rotation_matches_concrete_permutation(self):
        n = 5
        sym = SymVec.identity(n).rotated(2)
        plain = [3, 1, 4, 1, 5]
        concrete = rotate_vector(plain, 2)
        for i in range(n):
            coeff = sym.forms[i]
            self.assertEqual(sum(c * plain[j] for j, c in enumerate(coeff)),
                             concrete[i])

    def test_mask_and_add_symbolic_coefficients(self):
        n = 4
        sym = SymVec.identity(n).masked([1, 0, 1, 0])
        self.assertEqual(sym.forms[0], (1, 0, 0, 0))
        self.assertTrue(sym.slot_is_zero(1))
        self.assertEqual(sym.forms[2], (0, 0, 1, 0))
        self.assertTrue(sym.slot_is_zero(3))

        a = SymVec.identity(n)
        b = SymVec.identity(n).rotated(1)  # 槽 i = x_{i-1}
        s = SymVec.add_many([a, b])
        # 槽0：a 贡献 x0，b 的槽0 来自原槽3 的 x3
        self.assertEqual(s.forms[0], (1, 0, 0, 1))
        # 槽1：a 贡献 x1，b 的槽1 来自原槽0 的 x0
        self.assertEqual(s.forms[1], (1, 1, 0, 0))

        # 手工构造两个互换形式，验证逐分量整数相加
        v1 = SymVec(2, ((1, 0), (0, 1)))
        v2 = SymVec(2, ((0, 1), (1, 0)))
        swapped_sum = SymVec.add_many([v1, v2])
        self.assertEqual(swapped_sum.forms[0], (1, 1))
        self.assertEqual(swapped_sum.forms[1], (1, 1))


class TestEndToEndVerification(unittest.TestCase):
    def _spec(self):
        return spec_from_dict({
            "name": "tiny",
            "n_slots": 3,
            "input": "ct",
            "rotation_keys": [{"name": "R1", "shift": 1}],
            "productions": [
                {"id": "m0", "target": "k0", "op": "mask", "refs": ["ct"],
                 "mask": [1, 0, 0]},
                {"id": "r0", "target": "p0", "op": "rotate", "refs": ["k0"],
                 "key": "R1"},
                {"id": "m1", "target": "k1", "op": "mask", "refs": ["ct"],
                 "mask": [0, 1, 0]},
                {"id": "r1", "target": "p1", "op": "rotate", "refs": ["k1"],
                 "key": "R1"},
                {"id": "sum", "target": "out", "op": "add", "refs": ["p0", "p1"]},
            ],
            # p0: x0 -> 槽1；p1: x1 -> 槽2。故 out[1]=x0, out[2]=x1。
            "outputs": [
                {"target": "out", "slot": 1, "coefficients": [1, 0, 0]},
                {"target": "out", "slot": 2, "coefficients": [0, 1, 0]},
            ],
        })

    def test_symbolic_run_matches_contract(self):
        spec = self._spec()
        steps = tuple(spec.productions)  # 输入顺序已拓扑
        env = run_symbolic(spec, steps)
        self.assertEqual(env["out"].forms[1], (1, 0, 0))
        self.assertEqual(env["out"].forms[2], (0, 1, 0))
        self.assertTrue(env["out"].slot_is_zero(0))

    def test_plaintext_verification_accepts_synthetic(self):
        spec = self._spec()
        report = verify_plaintext(spec, tuple(spec.productions), [7, 9, 11])
        self.assertTrue(report.ok, report.zero_violations)
        self.assertEqual(report.env["out"][1], 7)
        self.assertEqual(report.env["out"][2], 9)
        self.assertEqual(report.env["out"][0], 0)

    def test_plaintext_verification_detects_wrong_input_length(self):
        spec = self._spec()
        with self.assertRaises(ValueError):
            verify_plaintext(spec, tuple(spec.productions), [1, 2])

    def test_concrete_helpers(self):
        self.assertEqual(mask_vector([1, 2, 3], [1, 0, 1]), [1, 0, 3])
        self.assertEqual(add_vectors([[1, 2], [3, 4], [5, 6]]), [9, 12])


if __name__ == "__main__":
    unittest.main(verbosity=2)
