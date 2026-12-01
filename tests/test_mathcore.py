"""Unit tests for the accumulator arithmetic and the renewal transform."""

import os
import random
import sys
import unittest
from itertools import islice

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offline_accumulator.errors import ReceiptEquationError
from offline_accumulator.mathcore import (
    accumulator_value,
    check_member_witness,
    is_prime,
    mod_inverse,
    pow_mod_signed,
    product,
    renew_member_witness,
    verify_receipt_equations,
    witness_value,
)
from offline_accumulator.registry import prime_generator


class TestPrimitives(unittest.TestCase):
    def test_product_empty_is_one(self) -> None:
        self.assertEqual(product(()), 1)
        self.assertEqual(product([2, 3, 5]), 30)
        self.assertEqual(product((7, 11, 13)), 1001)

    def test_is_prime_known_values(self) -> None:
        for prime in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 97, 281):
            self.assertTrue(is_prime(prime), msg=f"{prime} should be prime")
        for composite in (0, 1, 4, 6, 9, 100, 1000001):
            self.assertFalse(is_prime(composite), msg=f"{composite} should be composite")

    def test_mod_inverse(self) -> None:
        n = 1_000_001
        self.assertEqual(mod_inverse(7, n) * 7 % n, 1)
        self.assertEqual(mod_inverse(2, 7), 4)
        self.assertEqual(mod_inverse(3, 1000003) * 3 % 1000003, 1)
        with self.assertRaises(ValueError):
            mod_inverse(2, 4)

    def test_pow_mod_signed_negative_exponents(self) -> None:
        n = 1_000_001
        self.assertEqual(pow_mod_signed(7, 3, n), pow(7, 3, n))
        self.assertEqual(
            pow_mod_signed(7, -2, n), pow(pow(7, -1, n), 2, n)
        )
        self.assertEqual(
            pow_mod_signed(7, -1, n), mod_inverse(7, n)
        )
        with self.assertRaises(ValueError):
            pow_mod_signed(2, -1, 4)  # 2 is not invertible mod 4


class TestAccumulatorModel(unittest.TestCase):
    MODULUS = 1_000_001  # synthetic composite 101 * 9901
    BASE = 7
    ROSTER = (2, 3, 5, 7, 11)

    def test_accumulator_is_base_raised_to_representative_product(self) -> None:
        expected = pow(self.BASE, product(self.ROSTER), self.MODULUS)
        self.assertEqual(
            accumulator_value(self.BASE, self.ROSTER, self.MODULUS), expected
        )

    def test_each_member_witness_removes_own_representative(self) -> None:
        acc = accumulator_value(self.BASE, self.ROSTER, self.MODULUS)
        for rep in self.ROSTER:
            witness = witness_value(
                self.BASE, self.ROSTER, rep, self.MODULUS
            )
            self.assertTrue(
                check_member_witness(witness, rep, acc, self.MODULUS),
                msg=f"witness for rep {rep} failed",
            )
        # A random unrelated residue is not a valid witness.
        self.assertFalse(check_member_witness(123456, 2, acc, self.MODULUS))

    def _valid_receipt_values(self, deleted, added):
        old = pow(self.BASE, product(self.ROSTER), self.MODULUS)
        d_product = product(deleted)
        a_product = product(added)
        intermediate = pow(
            self.BASE, product(self.ROSTER) // d_product, self.MODULUS
        )
        final = pow(intermediate, a_product, self.MODULUS)
        return old, intermediate, final

    def test_equations_accept_many_delta_shapes(self) -> None:
        cases = (
            ((), (13, 17)),          # deletion empty -> intermediate == old
            ((2,), (13,)),           # one delete / one add
            ((5, 7, 11), (13, 17, 19)),  # simultaneous 3+3
            ((2, 3, 5, 7, 11), ()),  # delete everybody, no add
            ((), ()),                # null change
            ((2, 5), (13, 17, 19)),  # multi delete, multi add
        )
        for deleted, added in cases:
            with self.subTest(deleted=deleted, added=added):
                old, mid, final = self._valid_receipt_values(deleted, added)
                verify_receipt_equations(
                    old, mid, final, deleted, added, self.MODULUS
                )  # must not raise

    def test_empty_deletion_requires_intermediate_literally_equal_old(self) -> None:
        old = pow(self.BASE, product(self.ROSTER), self.MODULUS)
        mismatched = (old + 1) % self.MODULUS
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                old, mismatched, old, (), (), self.MODULUS
            )

    def test_deletion_equation_tamper_is_rejected(self) -> None:
        old, mid, final = self._valid_receipt_values((2, 5), (13,))
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                old, mid + 1, final, (2, 5), (13,), self.MODULUS
            )

    def test_addition_equation_tamper_is_rejected(self) -> None:
        old, mid, final = self._valid_receipt_values((2,), (13, 17))
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                old, mid, (final + 1) % self.MODULUS,
                (2,), (13, 17), self.MODULUS,
            )

    def test_out_of_range_residue_rejected(self) -> None:
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                0, self.MODULUS, 0, (), (), self.MODULUS
            )


class TestWitnessRenewalOracle(unittest.TestCase):
    """Renewed witnesses must equal the direct full-roster oracle."""

    MODULUS = 1_000_001
    BASE = 7

    def test_hand_computed_negative_beta_case(self) -> None:
        # Roster 2,3,5,7,11; self = 11; delete 2,3,5,7 (D=210); add 13.
        # Bezout gives alpha=2, beta=-37 and the renewed witness is g^13.
        roster = (2, 3, 5, 7, 11)
        self_rep = 11
        deleted = (2, 3, 5, 7)
        added = (13,)
        p_old = product(roster)
        d_product = product(deleted)
        a_product = product(added)
        old_witness = pow(self.BASE, p_old // self_rep, self.MODULUS)
        intermediate = pow(self.BASE, p_old // d_product, self.MODULUS)
        final = pow(intermediate, a_product, self.MODULUS)

        renewed = renew_member_witness(
            old_witness=old_witness,
            self_representative=self_rep,
            deleted=deleted,
            added=added,
            intermediate=intermediate,
            final_accumulator=final,
            modulus=self.MODULUS,
        )
        oracle = pow(
            self.BASE, p_old * a_product // d_product // self_rep, self.MODULUS
        )
        self.assertEqual(renewed, oracle)
        self.assertEqual(renewed, pow(self.BASE, 13, self.MODULUS))
        self.assertTrue(
            check_member_witness(renewed, self_rep, final, self.MODULUS)
        )

    def test_renewal_matches_oracle_on_random_transitions(self) -> None:
        rng = random.Random(20261202)
        pool = list(islice(prime_generator(), 48))
        for trial in range(60):
            with self.subTest(trial=trial):
                modulus = self.MODULUS if trial % 2 == 0 else 1_000_003
                base = self.BASE if trial % 2 == 0 else 2
                k = rng.randint(3, 9)
                roster = pool[:k]
                # At least one survivor so renewal is meaningful.
                delete_count = rng.randint(0, k - 1)
                deleted = tuple(rng.sample(roster, delete_count))
                remaining = [r for r in roster if r not in deleted]
                add_count = rng.randint(0, 4)
                candidates = [p for p in pool[k:] if p not in roster]
                added = tuple(rng.sample(candidates, min(add_count, len(candidates))))

                p_old = product(roster)
                d_product = product(deleted)
                a_product = product(added)
                intermediate = pow(base, p_old // d_product, modulus)
                final = pow(intermediate, a_product, modulus)
                p_new = p_old * a_product // d_product

                for self_rep in remaining:
                    old_witness = pow(base, p_old // self_rep, modulus)
                    renewed = renew_member_witness(
                        old_witness=old_witness,
                        self_representative=self_rep,
                        deleted=deleted,
                        added=added,
                        intermediate=intermediate,
                        final_accumulator=final,
                        modulus=modulus,
                    )
                    oracle = pow(base, p_new // self_rep, modulus)
                    self.assertEqual(
                        renewed,
                        oracle,
                        msg=(
                            f"trial {trial} rep {self_rep}: renewed witness "
                            "differs from full-roster oracle"
                        ),
                    )
                    self.assertTrue(
                        check_member_witness(renewed, self_rep, final, modulus)
                    )

    def test_renewal_refuses_deleted_self_representative(self) -> None:
        with self.assertRaises(ReceiptEquationError):
            renew_member_witness(
                old_witness=123,
                self_representative=5,
                deleted=(5,),
                added=(13,),
                intermediate=7,
                final_accumulator=999,
                modulus=self.MODULUS,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
