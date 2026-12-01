"""Tests for receipt canonical encoding, synthetic signatures and shape rules."""

import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offline_accumulator.errors import ReceiptFormatError, SignatureError
from offline_accumulator.receipt import (
    DEFAULT_RA_KEY,
    Receipt,
    build_receipt,
    canonical_bytes,
    receipt_identifier,
    validate_receipt_shape,
)

MODULUS = 1_000_001


def make_receipt(**overrides) -> Receipt:
    base = dict(
        prev_version=0,
        version=1,
        deleted=(5, 7),
        added=(13, 17),
        intermediate=112233,
        final=445566,
        signing_key=DEFAULT_RA_KEY,
    )
    base.update(overrides)
    signing_key = base.pop("signing_key")
    return build_receipt(**base, signing_key=signing_key)


class TestCanonicalAndSignature(unittest.TestCase):
    def test_id_is_stable_content_hash(self) -> None:
        r1 = make_receipt()
        r2 = make_receipt()
        self.assertEqual(r1.id, r2.id)
        self.assertEqual(len(r1.id), 64)
        self.assertEqual(receipt_identifier(r1), r1.id)

    def test_changing_any_field_changes_canonical_bytes_and_id(self) -> None:
        original = make_receipt()
        mutations = [
            replace(original, prev_version=1, version=2),
            replace(original, deleted=(3, 7)),
            replace(original, added=(13, 19)),
            replace(original, intermediate=original.intermediate + 1),
            replace(original, final=original.final + 1),
        ]
        for mutated in mutations:
            self.assertNotEqual(mutated.id, original.id)
            self.assertNotEqual(canonical_bytes(mutated), canonical_bytes(original))

    def test_signature_verifies_with_correct_key_only(self) -> None:
        receipt = make_receipt()
        self.assertTrue(receipt.verify_signature(DEFAULT_RA_KEY))
        self.assertTrue(receipt.verify_signature())  # default key
        self.assertFalse(receipt.verify_signature(b"a-different-key"))
        with self.assertRaises(SignatureError):
            receipt.require_valid_signature(b"wrong-key")
        receipt.require_valid_signature(DEFAULT_RA_KEY)  # no raise

    def test_tampered_field_keeps_old_signature_and_fails(self) -> None:
        receipt = make_receipt()
        tampered = replace(receipt, final=receipt.final + 1)
        self.assertNotEqual(tampered.signature, "")
        self.assertFalse(tampered.verify_signature(DEFAULT_RA_KEY))
        with self.assertRaises(SignatureError):
            tampered.require_valid_signature(DEFAULT_RA_KEY)

    def test_signature_is_hex_hmac(self) -> None:
        receipt = make_receipt()
        int(receipt.signature, 16)  # raises if not hex
        self.assertEqual(len(receipt.signature), 64)


class TestReceiptShape(unittest.TestCase):
    def test_valid_receipt_passes(self) -> None:
        validate_receipt_shape(make_receipt(), MODULUS)

    def test_version_must_be_consecutive(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(prev_version=0, version=2), MODULUS)
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(prev_version=-1, version=0), MODULUS)
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(prev_version=2, version=1), MODULUS)

    def test_representatives_must_be_prime(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(deleted=(4, 7)), MODULUS)
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(added=(9, 13)), MODULUS)

    def test_duplicate_representatives_rejected(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(deleted=(5, 5)), MODULUS)
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(added=(13, 13)), MODULUS)

    def test_deleted_and_added_must_be_disjoint(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(
                make_receipt(deleted=(5,), added=(5, 13)), MODULUS
            )

    def test_residues_must_be_canonical(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(intermediate=MODULUS), MODULUS)
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(make_receipt(final=-1), MODULUS)

    def test_missing_signature_rejected(self) -> None:
        unsigned = Receipt(
            prev_version=0,
            version=1,
            deleted=(),
            added=(2,),
            intermediate=1,
            final=2,
            signature="",
        )
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(unsigned, MODULUS)

    def test_non_integer_representative_rejected(self) -> None:
        with self.assertRaises(ReceiptFormatError):
            validate_receipt_shape(
                make_receipt(deleted=["five", 7]), MODULUS
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
