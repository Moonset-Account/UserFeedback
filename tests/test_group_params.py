"""群参数与素性工具的单元测试（全部离线、合成参数）。"""

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for _p in (ROOT, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: E402
from audit_relation import GroupParams, GroupParamsError, generate_group_params, is_prime  # noqa: E402
from audit_relation.synthetic import tiny_group  # noqa: E402


class TestPrimality(unittest.TestCase):
    def test_known_primes_and_composites(self):
        self.assertTrue(is_prime(2))
        self.assertTrue(is_prime(11))
        self.assertTrue(is_prime(23))
        self.assertTrue(is_prime(helpers.Q))
        self.assertTrue(is_prime(helpers.GROUP.p))
        self.assertFalse(is_prime(1))
        self.assertFalse(is_prime(0))
        self.assertFalse(is_prime(-7))
        self.assertFalse(is_prime(24))
        self.assertFalse(is_prime(helpers.Q * 2))

    def test_generate_group_params_small(self):
        params = generate_group_params(q_bits=20, rng=random.Random(42))
        params.ensure_valid()
        self.assertTrue(is_prime(params.q))
        self.assertTrue(is_prime(params.p))
        self.assertEqual((params.p - 1) % params.q, 0)
        self.assertEqual(pow(params.g, params.q, params.p), 1)
        self.assertEqual(pow(params.h, params.q, params.p), 1)
        self.assertNotEqual(params.g, params.h)


class TestGroupParamsValidation(unittest.TestCase):
    def test_embedded_and_tiny_params_valid(self):
        helpers.GROUP.ensure_valid()
        tiny_group().ensure_valid()
        self.assertEqual(pow(4, 11, 23), 1)
        self.assertEqual(pow(18, 11, 23), 1)

    def test_fingerprint_stable_and_distinct(self):
        self.assertEqual(helpers.GROUP.fingerprint(), helpers.GROUP.fingerprint())
        self.assertEqual(tiny_group().fingerprint(), tiny_group().fingerprint())
        # 不同群参数必须有不同指纹（证明 transcript 绑定群参数）。
        self.assertNotEqual(helpers.GROUP.fingerprint(), tiny_group().fingerprint())
        altered_h = GroupParams(23, 11, 4, 18)
        self.assertEqual(altered_h.fingerprint(), tiny_group().fingerprint())

    def test_composite_q_rejected(self):
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23, q=9, g=4, h=18).ensure_valid()

    def test_q_not_dividing_p_minus_1_rejected(self):
        # p=23 为素数，但 q=7 不整除 22
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23, q=7, g=2, h=3).ensure_valid()

    def test_generator_wrong_order_rejected(self):
        # g=5 不是 23 中阶为 11 的子群元素
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23, q=11, g=5, h=18).ensure_valid()

    def test_equal_bases_rejected(self):
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23, q=11, g=4, h=4).ensure_valid()

    def test_out_of_range_generator_rejected(self):
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23, q=11, g=23, h=18).ensure_valid()

    def test_non_integer_rejected(self):
        with self.assertRaises(GroupParamsError):
            GroupParams(p=23.0, q=11, g=4, h=18).ensure_valid()  # type: ignore[arg-type]

    def test_order_reduction_and_ops(self):
        g = tiny_group()
        self.assertEqual(g.reduce_order(12), 1)
        self.assertEqual(g.reduce_order(-1), 10)
        self.assertEqual(g.exponent(4, 11), 1)
        self.assertEqual(g.multiply(22, 22) % 23, 1)
        self.assertEqual(g.inverse(2) * 2 % 23, 1)
        self.assertTrue(g.is_subgroup_element(18))
        self.assertFalse(g.is_subgroup_element(5))


if __name__ == "__main__":
    unittest.main(verbosity=2)
