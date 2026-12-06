"""群参数与子群成员判定测试（合成小规模安全素数群）。"""

import context  # noqa: F401
import unittest

from harness import make_group, out_of_subgroup_element

from threshold_unseal import GroupParams


class TestGroupParams(unittest.TestCase):
    def setUp(self):
        self.group = make_group()

    def test_safe_prime_relation(self):
        p, q = self.group.p, self.group.q
        self.assertEqual(p, 2 * q + 1)

    def test_generator_has_prime_order(self):
        g, p, q = self.group.g, self.group.p, self.group.q
        self.assertNotEqual(g, 1)
        # g^q == 1 且 q 为素数 => g 的阶恰为 q。
        self.assertEqual(pow(g, q, p), 1)

    def test_identity_is_subgroup_member(self):
        self.assertTrue(self.group.in_subgroup(1))

    def test_zero_and_p_are_outside(self):
        self.assertFalse(self.group.in_subgroup(0))
        self.assertFalse(self.group.in_subgroup(self.group.p))
        self.assertFalse(self.group.in_subgroup(-1))

    def test_synthetic_outside_element_rejected(self):
        x = out_of_subgroup_element(self.group)
        self.assertFalse(self.group.in_subgroup(x))
        # 群外元素的阶为 2q：x^q == -1 mod p。
        self.assertEqual(pow(x, self.group.q, self.group.p), self.group.p - 1)

    def test_subgroup_closure(self):
        g, p, q = self.group.g, self.group.p, self.group.q
        for exponent in (1, 2, q - 1, q, q + 1, 2 * q):
            self.assertTrue(self.group.in_subgroup(pow(g, exponent, p)))

    def test_scalar_range(self):
        q = self.group.q
        self.assertTrue(self.group.is_scalar(0))
        self.assertTrue(self.group.is_scalar(q - 1))
        self.assertFalse(self.group.is_scalar(q))
        self.assertFalse(self.group.is_scalar(-1))

    def test_non_prime_order_rejected_by_construction_check(self):
        # 构造一个不满足安全素数关系的参数，成员判定应失效。
        bogus = GroupParams(p=self.group.p, q=self.group.q - 2, g=self.group.g)
        self.assertFalse(bogus.in_subgroup(self.group.g))


if __name__ == "__main__":
    unittest.main()
