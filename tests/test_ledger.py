"""Tests for the receipt log: chain order, reordering, duplicates, forks."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offline_accumulator import DirectoryAuthority
from offline_accumulator.errors import (
    ReceiptConflictError,
    ReceiptEquationError,
    SignatureError,
)
from offline_accumulator.ledger import IngestStatus, ReceiptLedger
from offline_accumulator.mathcore import (
    DEFAULT_BASE,
    DEFAULT_MODULUS,
    product,
    verify_receipt_equations,
)
from offline_accumulator.receipt import DEFAULT_RA_KEY, build_receipt


def authority_with_roster():
    auth = DirectoryAuthority()
    acc0 = auth.genesis({"a": 2, "b": 3, "c": 5, "d": 7})
    return auth, acc0


def make_ledger(acc0, **kwargs):
    return ReceiptLedger(
        modulus=DEFAULT_MODULUS,
        initial_version=0,
        initial_accumulator=acc0,
        verify_key=DEFAULT_RA_KEY,
        **kwargs,
    )


def chain_of_four(auth):
    """Return receipts R0..R3 forming a linear v0 -> v4 chain."""
    r0 = auth.change(0, add={"e": 11})
    r1 = auth.change(1, delete=["c"], add={"f": 13})
    r2 = auth.change(2, delete=["a"], add={"g": 17, "h": 19})
    r3 = auth.change(3, delete=["b", "d"], add={"i": 23})
    return [r0, r1, r2, r3]


class TestOrderedChainAndDuplicates(unittest.TestCase):
    def test_ordered_chain_commits_and_anchors_versions(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        receipts = chain_of_four(auth)

        for receipt in receipts:
            result = ledger.ingest(receipt)
            self.assertEqual(result.status, IngestStatus.APPLIED)
            self.assertEqual(result.applied, [receipt])

        self.assertEqual(ledger.head_version, 4)
        self.assertEqual(ledger.head_accumulator, auth.accumulator_at(4))
        self.assertEqual(
            [r.version for r in ledger.canonical_chain()], [1, 2, 3, 4]
        )
        for version in range(0, 5):
            self.assertEqual(
                ledger.accumulator_at(version), auth.accumulator_at(version)
            )
        ledger.reverify_chain()  # all equations must re-verify

    def test_duplicate_delivery_is_idempotent(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        r0 = auth.change(0, add={"e": 11})

        first = ledger.ingest(r0)
        second = ledger.ingest(r0)
        third = ledger.ingest(r0)

        self.assertEqual(first.status, IngestStatus.APPLIED)
        self.assertEqual(second.status, IngestStatus.DUPLICATE)
        self.assertEqual(third.status, IngestStatus.DUPLICATE)
        self.assertEqual(len(ledger.applied), 1)
        self.assertEqual(len(ledger.applied_ids), 1)
        self.assertEqual(ledger.head_version, 1)

    def test_reversed_delivery_buffers_then_flushes_in_chain_order(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        receipts = chain_of_four(auth)

        statuses = []
        last_result = None
        for receipt in reversed(receipts):
            result = ledger.ingest(receipt)
            statuses.append(result.status)
            last_result = result

        self.assertEqual(
            statuses,
            [
                IngestStatus.PENDING,
                IngestStatus.PENDING,
                IngestStatus.PENDING,
                IngestStatus.APPLIED,
            ],
        )
        # The final ingestion flushed the whole chain in canonical order.
        self.assertEqual(last_result.applied, receipts)
        self.assertEqual(
            [r.version for r in ledger.canonical_chain()], [1, 2, 3, 4]
        )
        self.assertEqual(ledger.head_accumulator, auth.accumulator_at(4))
        self.assertEqual(ledger.pending, {})

    def test_duplicate_while_pending_is_collapsed(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        receipts = chain_of_four(auth)
        r3 = receipts[3]  # prev v3, anchor missing
        self.assertEqual(ledger.ingest(r3).status, IngestStatus.PENDING)
        # Re-delivering the same pending receipt is a duplicate, not a second buffer.
        self.assertEqual(ledger.ingest(r3).status, IngestStatus.DUPLICATE)
        self.assertEqual(len(ledger.pending[3]), 1)


class TestForkDetection(unittest.TestCase):
    def _two_branch_receipts(self):
        """Two individually-valid signed branches from one v0 anchor.

        Branch A is produced by the authority (delete c/rep5, add d/rep7).
        Branch B is hand-built against the same A0 (delete b/rep3, add zoe/rep11).
        """
        auth = DirectoryAuthority()
        acc0 = auth.genesis({"a": 2, "b": 3, "c": 5})
        r_a = auth.change(0, delete=["c"], add={"d": 7})
        deleted_b = (3,)
        added_b = (11,)
        p0 = product((2, 3, 5))
        mid_b = pow(DEFAULT_BASE, p0 // product(deleted_b), DEFAULT_MODULUS)
        final_b = pow(mid_b, product(added_b), DEFAULT_MODULUS)
        r_b = build_receipt(
            0, 1, deleted_b, added_b, mid_b, final_b, DEFAULT_RA_KEY
        )
        return auth, acc0, r_a, r_b

    def test_two_distinct_receipts_same_predecessor_do_not_mix(self) -> None:
        auth, acc0, r_a, r_b = self._two_branch_receipts()
        ledger = make_ledger(acc0)

        self.assertTrue(r_a.verify_signature())
        self.assertTrue(r_b.verify_signature())
        # Both branches are individually mathematically valid against the anchor.
        verify_receipt_equations(
            acc0, r_a.intermediate, r_a.final, r_a.deleted, r_a.added, DEFAULT_MODULUS
        )
        verify_receipt_equations(
            acc0, r_b.intermediate, r_b.final, r_b.deleted, r_b.added, DEFAULT_MODULUS
        )

        ledger.ingest(r_a)
        with self.assertRaises(ReceiptConflictError) as ctx:
            ledger.ingest(r_b)
        self.assertIn("predecessor version 0", str(ctx.exception))

        # Canonical chain stays on branch A; branch B is recorded, not applied.
        self.assertEqual(ledger.applied, [r_a])
        self.assertEqual(ledger.head_accumulator, r_a.final)
        self.assertEqual(ledger.acc_at_version[1], r_a.final)
        self.assertEqual(ledger.committed_successor[0], r_a.id)
        self.assertEqual(len(ledger.conflicts), 1)
        self.assertEqual(ledger.conflicts[0].incoming_id, r_b.id)
        self.assertIn(r_b, ledger.rejected)

        # Cross-branch field combinations must fail the mandated equations.
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                acc0, r_a.intermediate, r_b.final,
                r_a.deleted, r_b.added, DEFAULT_MODULUS,
            )
        with self.assertRaises(ReceiptEquationError):
            verify_receipt_equations(
                acc0, r_b.intermediate, r_a.final,
                r_b.deleted, r_a.added, DEFAULT_MODULUS,
            )

        # The canonical branch can continue with its own downstream receipt.
        r_a2 = auth.change(1, delete=["a"], add={"e": 11})
        result = ledger.ingest(r_a2)
        self.assertEqual(result.status, IngestStatus.APPLIED)
        self.assertEqual(ledger.head_version, 2)
        self.assertEqual(ledger.canonical_chain(), (r_a, r_a2))

    def test_fork_order_is_symmetric(self) -> None:
        _, acc0, r_a, r_b = self._two_branch_receipts()
        ledger = make_ledger(acc0)
        ledger.ingest(r_b)
        with self.assertRaises(ReceiptConflictError):
            ledger.ingest(r_a)
        self.assertEqual(ledger.applied, [r_b])
        self.assertEqual(ledger.head_accumulator, r_b.final)

    def test_pending_group_with_two_distinct_receipts_is_conflict(self) -> None:
        ledger = ReceiptLedger(
            modulus=DEFAULT_MODULUS,
            initial_version=5,
            initial_accumulator=12345,
            verify_key=DEFAULT_RA_KEY,
        )
        # Two well-formed, correctly signed receipts awaiting anchor v9.
        r1 = build_receipt(9, 10, (2,), (11,), 100, 200, DEFAULT_RA_KEY)
        r2 = build_receipt(9, 10, (3,), (13,), 300, 400, DEFAULT_RA_KEY)
        self.assertEqual(ledger.ingest(r1).status, IngestStatus.PENDING)
        self.assertEqual(ledger.ingest(r2).status, IngestStatus.PENDING)
        # Anchor the missing version and flush; the fork must be recorded.
        ledger.acc_at_version[9] = 999
        committed = ledger._flush_pending()
        self.assertEqual(committed, [])
        self.assertEqual(len(ledger.conflicts), 1)
        self.assertEqual(len(ledger.applied), 0)
        self.assertEqual(ledger.pending, {})


class TestBadReceiptsRejected(unittest.TestCase):
    def test_wrong_signing_key_rejected(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        bad = auth.change(0, add={"e": 11})
        # Re-sign the same payload with a different key by rebuilding fields.
        bad = build_receipt(
            bad.prev_version, bad.version, bad.deleted, bad.added,
            bad.intermediate, bad.final, signing_key=b"attacker-key",
        )
        with self.assertRaises(SignatureError):
            ledger.ingest(bad)
        self.assertEqual(ledger.applied, [])
        self.assertEqual(ledger.seen_ids, set())

    def test_tampered_signed_field_rejected(self) -> None:
        auth, acc0 = authority_with_roster()
        ledger = make_ledger(acc0)
        receipt = auth.change(0, add={"e": 11})
        tampered = build_receipt(
            receipt.prev_version, receipt.version, receipt.deleted,
            receipt.added, receipt.intermediate, (receipt.final + 1) % DEFAULT_MODULUS,
            signing_key=DEFAULT_RA_KEY,  # valid signature over tampered values
        )
        # Signature itself is valid (re-signed), but the equations must fail.
        with self.assertRaises(ReceiptEquationError):
            ledger.ingest(tampered)
        self.assertEqual(ledger.applied, [])

    def test_unsigned_like_receipt_rejected_by_shape(self) -> None:
        from offline_accumulator.receipt import Receipt
        from offline_accumulator.errors import ReceiptFormatError

        ledger = make_ledger(1)
        bad = Receipt(0, 1, (2,), (), 1, 2, signature="")
        with self.assertRaises(ReceiptFormatError):
            ledger.ingest(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
