"""Boundary and convention tests: empty sets, full deletion, null receipts,
mid-chain gate anchors, registry uniqueness and alternative parameters."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offline_accumulator import (
    CredentialStatus,
    DirectoryAuthority,
    OfflineGate,
    ReceiptEquationError,
    ReceiptLedger,
    check_member_witness,
)
from offline_accumulator.errors import RegistryError
from offline_accumulator.receipt import DEFAULT_RA_KEY, build_receipt
from offline_accumulator.wallet import KIND_RENEWED


class TestEmptyAndNullDeltas(unittest.TestCase):
    def test_addition_only_receipt_forces_intermediate_equals_old(self) -> None:
        auth = DirectoryAuthority()
        acc0 = auth.genesis({"a": 2, "b": 3})
        receipt = auth.change(0, add={"c": 5})  # deletion empty
        self.assertEqual(receipt.deleted, ())
        self.assertEqual(receipt.intermediate, acc0)

        ledger = ReceiptLedger(initial_accumulator=acc0, verify_key=DEFAULT_RA_KEY)
        gate = OfflineGate(
            member_id="a", witness=auth.witness_for("a", 0),
            start_accumulator=acc0, representative=2,
            modulus=auth.modulus, ledger=ledger,
        )
        delivery = gate.receive(receipt)
        self.assertEqual(delivery.status.value, "applied")
        self.assertEqual(delivery.transitions[0].kind, KIND_RENEWED)
        old_w = auth.witness_for("a", 0)
        # Addition product is 5; the addition-only update is W' = W^5.
        self.assertEqual(gate.credential.witness, pow(old_w, 5, auth.modulus))
        self.assertTrue(gate.verify_current_credential())

    def test_null_change_receipt_is_accepted_and_witness_unchanged(self) -> None:
        auth = DirectoryAuthority()
        acc0 = auth.genesis({"a": 2, "b": 3})
        # Hand-build a signed null-delta receipt (M = N = A0).
        null_receipt = build_receipt(
            0, 1, (), (), acc0, acc0, DEFAULT_RA_KEY
        )
        gate = OfflineGate(
            member_id="a", witness=auth.witness_for("a", 0),
            start_accumulator=acc0, representative=2,
            modulus=auth.modulus,
            ledger=ReceiptLedger(initial_accumulator=acc0),
        )
        before = gate.credential.witness
        delivery = gate.receive(null_receipt)
        self.assertEqual(delivery.status.value, "applied")
        self.assertEqual(delivery.transitions[0].kind, KIND_RENEWED)
        self.assertEqual(gate.credential.witness, before)
        self.assertTrue(gate.verify_current_credential())

    def test_empty_deletion_with_wrong_intermediate_is_rejected_even_if_signed(self) -> None:
        auth = DirectoryAuthority()
        acc0 = auth.genesis({"a": 2, "b": 3})
        # A properly signed receipt whose intermediate lies about equality.
        bad = build_receipt(
            0, 1, (), (5,), (acc0 + 1) % auth.modulus,
            pow((acc0 + 1) % auth.modulus, 5, auth.modulus),
            DEFAULT_RA_KEY,
        )
        ledger = ReceiptLedger(initial_accumulator=acc0)
        with self.assertRaises(ReceiptEquationError):
            ledger.ingest(bad)
        self.assertEqual(ledger.applied, [])


class TestDeleteAllThenAdd(unittest.TestCase):
    def test_delete_every_representative_then_new_roster(self) -> None:
        auth = DirectoryAuthority()
        acc0 = auth.genesis({"a": 2, "b": 3, "c": 5})
        old_witnesses = {m: auth.witness_for(m, 0) for m in ("a", "b", "c")}

        r1 = auth.change(0, delete=["a", "b", "c"], add={"x": 7, "y": 11})
        # Post-deletion product is empty -> intermediate is g^1 = base.
        self.assertEqual(r1.deleted, (2, 3, 5))
        self.assertEqual(r1.intermediate, auth.base)
        self.assertEqual(
            pow(r1.intermediate, 2 * 3 * 5, auth.modulus), acc0
        )
        self.assertEqual(r1.final, auth.accumulator_at(1))

        ledger = ReceiptLedger(initial_accumulator=acc0)
        ledger.ingest(r1)
        self.assertEqual(ledger.head_accumulator, r1.final)

        # Each departing member runs its own gate with its own receipt log.
        for member, rep in (("a", 2), ("b", 3), ("c", 5)):
            gate = OfflineGate(
                member_id=member, witness=old_witnesses[member],
                start_accumulator=acc0, representative=rep,
                modulus=auth.modulus,
            )
            delivery = gate.receive(r1)
            self.assertEqual(
                delivery.transitions[0].kind, "revoked"
            )
            self.assertEqual(gate.credential.status, CredentialStatus.REVOKED)
            self.assertFalse(
                check_member_witness(
                    old_witnesses[member], rep, r1.final, auth.modulus
                )
            )

        # New roster members have valid witnesses at the new accumulator.
        for member, rep in (("x", 7), ("y", 11)):
            w = auth.witness_for(member, 1)
            self.assertTrue(
                check_member_witness(w, rep, r1.final, auth.modulus)
            )


class TestMidChainGateAnchor(unittest.TestCase):
    def test_gate_starting_at_version_one_only_needs_later_receipts(self) -> None:
        auth = DirectoryAuthority()
        auth.genesis({"a": 2, "b": 3, "c": 5})
        r0 = auth.change(0, add={"d": 7})          # v1
        r1 = auth.change(1, delete=["c"], add={"e": 11})  # v2
        r2 = auth.change(2, delete=["a"], add={"f": 13})  # v3

        # The gate's legacy credential is d's witness at v1 (d survived).
        d_witness_v1 = auth.witness_for("d", 1)
        gate = OfflineGate(
            member_id="d",
            witness=d_witness_v1,
            start_accumulator=auth.accumulator_at(1),
            start_version=1,
            representative=7,
        )
        # Deliver the later receipts in reverse order to exercise buffering.
        gate.receive(r2)
        gate.receive(r1)
        self.assertEqual(gate.ledger.head_version, 3)
        self.assertTrue(gate.verify_current_credential())
        self.assertEqual(gate.credential.witness, auth.witness_for("d", 3))
        # The v0->v1 receipt is older than the gate anchor: buffered, not applied.
        result = gate.ledger.ingest(r0)
        self.assertEqual(result.status.value, "pending")
        self.assertEqual(gate.ledger.applied, [r1, r2])


class TestRegistryRules(unittest.TestCase):
    def test_explicit_prime_must_be_prime_and_unique(self) -> None:
        from offline_accumulator.registry import PrimeRegistry

        registry = PrimeRegistry()
        self.assertEqual(registry.assign("alice", 2), 2)
        with self.assertRaises(RegistryError):
            registry.assign("bob", 2)  # reuse
        with self.assertRaises(RegistryError):
            registry.assign("carol", 4)  # not prime
        self.assertEqual(registry.assign("alice"), 3)  # re-register -> fresh
        self.assertEqual(registry.representative("alice"), 3)
        self.assertEqual(registry.history["alice"], [2, 3])
        self.assertIn(2, registry.used_primes())
        self.assertIn(3, registry.used_primes())

    def test_auto_allocation_never_repeats_and_skips_consumed(self) -> None:
        from offline_accumulator.registry import PrimeRegistry

        registry = PrimeRegistry()
        first = registry.allocate("x", 97)
        second = registry.allocate("y")
        third = registry.allocate("z")
        self.assertNotIn(second, (first, third))
        self.assertNotEqual(second, third)
        self.assertTrue(all(p in registry.used_primes() for p in (first, second, third)))


class TestAlternativeParameters(unittest.TestCase):
    def test_prime_modulus_and_different_base(self) -> None:
        # 1_000_003 is used here merely as another small odd modulus; the
        # library only requires the base to be invertible (gcd(2, n) = 1).
        modulus = 1_000_003
        base = 2
        auth = DirectoryAuthority(modulus=modulus, base=base)
        acc0 = auth.genesis({"a": 2, "b": 3, "c": 5})
        w_a0 = auth.witness_for("a", 0)
        r1 = auth.change(0, delete=["b"], add={"d": 7, "e": 11})

        gate = OfflineGate(
            member_id="a", witness=w_a0, start_accumulator=acc0,
            representative=2, modulus=modulus,
        )
        delivery = gate.receive(r1)
        self.assertEqual(delivery.status.value, "applied")
        self.assertTrue(gate.verify_current_credential())
        self.assertEqual(gate.credential.witness, auth.witness_for("a", 1))
        self.assertTrue(
            check_member_witness(
                auth.witness_for("d", 1), 7, auth.accumulator_at(1), modulus
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
