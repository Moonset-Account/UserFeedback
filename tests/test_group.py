"""Tests for group-parameter validation and arithmetic."""

import unittest

from ringcred.group import (
    GroupError,
    PrimeOrderGroup,
    build_alternate_group,
    build_alternate_group_2,
    build_small_group,
    build_valid_group_set,
    is_probable_prime,
)


class PrimeTest(unittest.TestCase):
    def test_known_primes(self):
        for p in (2, 3, 5, 7, 191, 383, 1021, 23747, 4967, 10211, 2 ** 31 - 1):
            self.assertTrue(is_probable_prime(p), p)

    def test_known_composites(self):
        for n in (0, 1, 4, 9, 21, 100, 383 * 191, 2 ** 31, 23747 * 4967):
            self.assertFalse(is_probable_prime(n), n)


class FixtureValidation(unittest.TestCase):
    def test_primary_fixture_is_a_valid_group(self):
        g = build_small_group()
        self.assertEqual((g.p, g.q, g.g, g.element_size), (23747, 383, 11364, 4))
        self.assertEqual(pow(g.g, g.q, g.p), 1)
        self.assertNotEqual(g.g, 1)
        self.assertTrue(g.is_member(g.g))

    def test_every_fixture_is_independent(self):
        groups = build_valid_group_set()
        self.assertEqual(len(groups), 3)
        params = {(g.p, g.q, g.g) for g in groups}
        self.assertEqual(len(params), 3)

    def test_generator_order_is_exactly_q(self):
        # q is prime, so checking g^q == 1 and g != 1 proves order q.
        for g in build_valid_group_set():
            self.assertEqual(pow(g.g, g.q, g.p), 1)
            self.assertNotEqual(pow(g.g, 1, g.p), 1)
            for prime_divisor in self._prime_divisors(g.q):
                self.assertNotEqual(pow(g.g, g.q // prime_divisor, g.p), 1)

    @staticmethod
    def _prime_divisors(n):
        out = []
        d = 2
        while d * d <= n:
            if n % d == 0:
                out.append(d)
                while n % d == 0:
                    n //= d
            d += 1
        if n > 1:
            out.append(n)
        return out


class InvalidGroupRejected(unittest.TestCase):
    def test_non_prime_p(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23746, q=383, g=11364, element_size=4)

    def test_non_prime_q(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=766, g=11364, element_size=4)

    def test_q_not_dividing_p_minus_one(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=191, g=11364, element_size=4)

    def test_generator_of_wrong_order(self):
        # 11364^2 has order 383/2?  Pick an element of order 2: p-1 itself.
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=1, element_size=4)
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=23746, element_size=4)

    def test_generator_out_of_range(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=0, element_size=4)
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=23747, element_size=4)

    def test_bad_element_size(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=11364, element_size=0)
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p=23747, q=383, g=11364, element_size=1)

    def test_non_integer_parameters(self):
        with self.assertRaises(GroupError):
            PrimeOrderGroup(p="23747", q=383, g=11364, element_size=4)


class MembershipAndArithmetic(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()

    def test_membership_excludes_zero_one_and_non_members(self):
        for value in (0, 1, self.g.p, self.g.p + 1, -1, 2, 4, 5):
            self.assertFalse(self.g.is_member(value), value)
        self.assertFalse(self.g.is_member("11364"))
        self.assertFalse(self.g.is_member(True))
        # 3 happens to lie in this fixture's subgroup; that is fine, it is a
        # legitimate member and membership is tested by the order check above.
        self.assertTrue(self.g.is_member(3))

    def test_scalar_range(self):
        self.assertTrue(self.g.is_scalar(0))
        self.assertTrue(self.g.is_scalar(self.g.q - 1))
        self.assertFalse(self.g.is_scalar(self.g.q))
        self.assertFalse(self.g.is_scalar(-1))
        self.assertFalse(self.g.is_scalar(True))

    def test_inverse_and_division(self):
        g = self.g
        a = pow(g.g, 5, g.p)
        b = pow(g.g, 7, g.p)
        self.assertEqual(g.mul(a, g.inv(a)), 1)
        self.assertEqual(g.div(a, b), pow(g.g, 5 - 7, g.p))

    def test_scalar_inverse(self):
        g = self.g
        for s in (1, 7, 200):
            self.assertEqual((s * g.scalar_inv(s)) % g.q, 1)
        with self.assertRaises(GroupError):
            g.scalar_inv(0)

    def test_exp_rejects_bad_operands(self):
        with self.assertRaises(GroupError):
            self.g.exp(2, 3)  # 2 is outside the order-383 subgroup
        with self.assertRaises(GroupError):
            self.g.exp(self.g.g, self.g.q)
        with self.assertRaises(GroupError):
            self.g.exp(self.g.g, -1)

    def test_identity_is_allowed_in_intermediate_arithmetic(self):
        # A ring term g^s * P^c can legitimately be the identity (c == 0, s == 0).
        g = self.g
        self.assertTrue(g.is_group_element(1))
        self.assertFalse(g.is_member(1))
        self.assertEqual(g.exp(g.g, 0), 1)
        self.assertEqual(g.mul(1, g.g), g.g)
        self.assertEqual(g.mul(g.g, 1), g.g)
        a = pow(g.g, 4, g.p)
        self.assertEqual(g.div(a, a), 1)
        self.assertEqual(g.inv(1), 1)

    def test_mul_rejects_bad_operands(self):
        with self.assertRaises(GroupError):
            self.g.mul(2, self.g.g)  # not in the subgroup
        with self.assertRaises(GroupError):
            self.g.mul(self.g.g, self.g.p)
        with self.assertRaises(GroupError):
            self.g.mul(self.g.g, 0)

    def test_distinct_groups_do_not_mix(self):
        other = build_alternate_group()
        # An element must be a member of its own group, not necessarily the other.
        self.assertFalse(other.is_member(self.g.g) and self.g.is_member(other.g))

    def test_encoding_round_trip_and_overflow(self):
        g = self.g
        encoded = g.encode(g.g)
        self.assertEqual(len(encoded), g.element_size)
        self.assertEqual(int.from_bytes(encoded, "big"), g.g)
        # Generic encoding accepts the identity; member encoding does not.
        self.assertEqual(int.from_bytes(g.encode(1), "big"), 1)
        with self.assertRaises(GroupError):
            g.encode(2)
        with self.assertRaises(GroupError):
            g.encode_member(1)
        with self.assertRaises(GroupError):
            g.encode_scalar(g.q)

    def test_digest_part_length_prefixing_is_unambiguous(self):
        parts = self.g.encode_digest_parts(b"ab", b"c")
        self.assertEqual(parts, b"\x00\x00\x00\x02ab\x00\x00\x00\x01c")


class AlternateGroups(unittest.TestCase):
    def test_alternate_groups_are_valid(self):
        for g in (build_alternate_group(), build_alternate_group_2()):
            self.assertEqual(pow(g.g, g.q, g.p), 1)
            self.assertNotEqual(g.g, 1)
            self.assertTrue(g.is_member(g.g))


if __name__ == "__main__":
    unittest.main()
