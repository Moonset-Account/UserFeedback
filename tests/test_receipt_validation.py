"""Unit checks for the defensive receipt validator and malformed events."""

import unittest

from federated_logout import (
    Receipt,
    ReceiptKind,
    ReceiptOutcome,
    validate_receipt,
)


def receipt(**overrides):
    base = dict(
        receipt_id="r1",
        sso_session_id="sso-1",
        leaf_session_id="leaf-1",
        kind=ReceiptKind.COMPLETE_RECEIPT,
        received_at=1.0,
        valid=True,
        complete=True,
    )
    base.update(overrides)
    return Receipt(**base)


class ReceiptValidationTests(unittest.TestCase):
    def test_valid_complete_receipt_passes(self):
        self.assertIsNone(validate_receipt(receipt()))

    def test_missing_correlation_ids_rejected(self):
        self.assertEqual(
            validate_receipt(receipt(receipt_id="")),
            ReceiptOutcome.REJECTED_CORRELATION,
        )
        self.assertEqual(
            validate_receipt(receipt(sso_session_id="")),
            ReceiptOutcome.REJECTED_CORRELATION,
        )
        self.assertEqual(
            validate_receipt(receipt(leaf_session_id="")),
            ReceiptOutcome.REJECTED_CORRELATION,
        )

    def test_invalid_flag_rejected(self):
        self.assertEqual(
            validate_receipt(receipt(valid=False)),
            ReceiptOutcome.REJECTED_INVALID,
        )

    def test_incomplete_settlement_receipt_rejected(self):
        self.assertEqual(
            validate_receipt(receipt(complete=False)),
            ReceiptOutcome.REJECTED_INCOMPLETE,
        )

    def test_delivery_ack_is_not_subject_to_completeness_rule(self):
        # An ack may carry a partial payload; its weakness is its kind, not
        # a completeness rejection.
        ack = receipt(kind=ReceiptKind.DELIVERY_ACK, complete=False)
        self.assertIsNone(validate_receipt(ack))

    def test_unknown_kind_token_rejected_as_correlation(self):
        self.assertEqual(
            validate_receipt(receipt(kind="not-a-real-kind")),
            ReceiptOutcome.REJECTED_CORRELATION,
        )

    def test_non_receipt_object_rejected(self):
        self.assertEqual(
            validate_receipt(object()),
            ReceiptOutcome.REJECTED_CORRELATION,
        )


if __name__ == "__main__":
    unittest.main()
