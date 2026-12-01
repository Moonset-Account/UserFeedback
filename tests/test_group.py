"""Tests for group parameters, membership tests and canonical encoding."""

import unittest

import _bootstrap  # noqa: F401  (sys.path bootstrap under python -I)
from admission.group import DEFAULT_GROUP, Group


class GroupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.group = DEFAULT_GROUP

    def test_safe_prime_relation(self) -> None:
        self.assertEqual(self.group.p, 2 * self.group.q + 1)

    def test_generators_have_order_q(self) -> None:
        for gen in (self.group.g, self.group.h):
            self.assertEqual(pow(gen, self.group.q, self.group.p), 1)
            self.assertNotIn(gen, (0, 1))
        self.assertNotEqual(self.group.g, self.group.h)

    def test_validate_accepts_default_group(self) -> None:
        self.group.validate()

    def test_validate_rejects_bad_shape(self) -> None:
        bad = Group(p=self.group.p, q=self.group.q + 2, g=self.group.g, h=self.group.h)
        with self.assertRaises(ValueError):
            bad.validate()

    def test_membership_accepts_subgroup_elements(self) -> None:
        self.assertTrue(self.group.is_element(self.group.g))
        self.assertTrue(self.group.is_element(pow(self.group.g, 1234567, self.group.p)))
        self.assertTrue(self.group.is_element(pow(self.group.h, 3, self.group.p)))

    def test_membership_rejects_outside_subgroup(self) -> None:
        # In a safe-prime group, -1 has order 2 and is not in the order-q
        # subgroup (q is odd), so it is a concrete non-member witness.
        self.assertFalse(self.group.is_element(self.group.p - 1))
        self.assertFalse(self.group.is_element(0))
        self.assertFalse(self.group.is_element(1))
        self.assertFalse(self.group.is_element(self.group.p))
        self.assertFalse(self.group.is_element(-self.group.g))
        self.assertFalse(self.group.is_element("16"))
        self.assertFalse(self.group.is_element(True))

    def test_scalar_range(self) -> None:
        self.assertTrue(self.group.is_scalar(0))
        self.assertTrue(self.group.is_scalar(self.group.q - 1))
        self.assertFalse(self.group.is_scalar(self.group.q))
        self.assertFalse(self.group.is_scalar(-1))
        self.assertFalse(self.group.is_scalar(1.5))
        self.assertFalse(self.group.is_scalar(False))

    def test_canonical_encoding_is_fixed_length_and_order_stable(self) -> None:
        enc_zero = self.group.encode_int(0)
        enc_max = self.group.encode_int(self.group.q - 1)
        self.assertEqual(len(enc_zero), self.group.int_len)
        self.assertEqual(len(enc_max), self.group.int_len)
        self.assertEqual(enc_zero, b"\x00" * self.group.int_len)
        self.assertEqual(int.from_bytes(enc_max, "big"), self.group.q - 1)
        elem_enc = self.group.encode_elem(self.group.g)
        self.assertEqual(len(elem_enc), self.group.elem_len)
        self.assertEqual(int.from_bytes(elem_enc, "big"), self.group.g)

    def test_encode_rejects_out_of_range(self) -> None:
        with self.assertRaises(ValueError):
            self.group.encode_int(self.group.q)
        with self.assertRaises(ValueError):
            self.group.encode_elem(self.group.p - 1)

    def test_challenge_is_deterministic_and_scalar(self) -> None:
        transcript = b"some transcript bytes"
        first = self.group.hash_challenge(transcript)
        second = self.group.hash_challenge(transcript)
        self.assertEqual(first, second)
        self.assertTrue(0 <= first < self.group.q)
        self.assertNotEqual(
            first, self.group.hash_challenge(transcript + b"x")
        )


if __name__ == "__main__":
    unittest.main()
