"""Batch admission, receipt issuance and duplicate-report tests."""

from __future__ import annotations

import hashlib
import unittest

import _bootstrap  # noqa: F401  (sys.path bootstrap under python -I)
from admission.group import DEFAULT_GROUP
from admission.report import encode_receipt_payload
from admission.synthetic import make_synthetic_report
from admission.verifier import (
    STAGE_BIT_PROOFS,
    STAGE_DUPLICATE,
    STAGE_STRUCTURE,
    admit_batch,
)

GROUP = DEFAULT_GROUP
L, U, B = 100, 200, 8


def build_batch() -> list:
    reports = []
    for i, usage in enumerate((L, 125, 175, U)):
        reports.append(
            make_synthetic_report(
                tenant=f"tenant-{i}",
                period="2026-11",
                unit="kwh",
                lower=L,
                upper=U,
                b=B,
                usage=usage,
                seed=100 + i,
            )
        )
    # Same tenants, next billing period: not duplicates.
    for i, usage in enumerate((L, U)):
        reports.append(
            make_synthetic_report(
                tenant=f"tenant-{i}",
                period="2026-12",
                unit="kwh",
                lower=L,
                upper=U,
                b=B,
                usage=usage,
                seed=200 + i,
            )
        )
    return reports


class BatchTests(unittest.TestCase):
    def test_clean_batch_issues_receipt(self) -> None:
        reports = build_batch()
        result = admit_batch(reports)
        self.assertTrue(result.accepted)
        self.assertIsNotNone(result.receipt)
        self.assertEqual(result.failures, ())
        self.assertEqual(result.receipt.count, len(reports))
        self.assertEqual(len(result.receipt.accepted_keys), len(reports))

    def test_receipt_hash_is_independently_recomputable(self) -> None:
        reports = build_batch()
        result = admit_batch(reports)
        payload = encode_receipt_payload(reports, GROUP)
        digest = hashlib.sha256(payload).digest()
        self.assertEqual(result.receipt.payload_hash_hex, digest.hex())
        expected_id = hashlib.sha256(b"admission/receipt-id/v1" + digest).hexdigest()
        self.assertEqual(result.receipt.receipt_id, expected_id)

    def test_receipt_is_deterministic_for_same_batch(self) -> None:
        reports = build_batch()
        first = admit_batch(reports).receipt
        second = admit_batch(list(reports)).receipt
        self.assertEqual(first.receipt_id, second.receipt_id)

    def test_receipt_changes_when_batch_changes(self) -> None:
        reports = build_batch()
        base = admit_batch(reports).receipt
        changed = admit_batch(reports[:-1]).receipt
        self.assertNotEqual(base.receipt_id, changed.receipt_id)

    def test_exact_duplicate_same_tenant_period_unit_rejected(self) -> None:
        first = make_synthetic_report(
            tenant="t-dup", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=130, seed=1,
        )
        duplicate = make_synthetic_report(
            tenant="t-dup", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=130, seed=2,
        )
        result = admit_batch([first, duplicate])
        self.assertFalse(result.accepted)
        self.assertIsNone(result.receipt)
        self.assertEqual(len(result.failures), 1)
        failure = result.failures[0]
        self.assertEqual(failure.stage, STAGE_DUPLICATE)
        self.assertEqual(failure.index, 1)
        self.assertEqual((failure.tenant, failure.period, failure.unit),
                         ("t-dup", "2026-11", "kwh"))

    def test_same_tenant_same_period_different_unit_is_not_duplicate(self) -> None:
        kwh = make_synthetic_report(
            tenant="t-multi", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=130, seed=1,
        )
        gb = make_synthetic_report(
            tenant="t-multi", period="2026-11", unit="gb",
            lower=L, upper=U, b=B, usage=130, seed=2,
        )
        result = admit_batch([kwh, gb])
        self.assertTrue(result.accepted, msg=str(result.failures))

    def test_cross_period_reports_coexist_but_repeated_period_fails(self) -> None:
        # Three periods, two of them identical on the full key -> one duplicate.
        periods = ("2026-09", "2026-10", "2026-10")
        reports = [
            make_synthetic_report(
                tenant="t-series", period=period, unit="kwh",
                lower=L, upper=U, b=B, usage=150, seed=300 + i,
            )
            for i, period in enumerate(periods)
        ]
        result = admit_batch(reports)
        self.assertFalse(result.accepted)
        stages = {f.stage for f in result.failures}
        self.assertEqual(stages, {STAGE_DUPLICATE})
        self.assertEqual(result.failures[0].index, 2)

    def test_mixed_batch_collects_each_failure_with_stage(self) -> None:
        good = make_synthetic_report(
            tenant="ok", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=150, seed=1,
        )
        bad_commit = make_synthetic_report(
            tenant="bad-c", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=150, seed=2,
        )
        import dataclasses

        bad_commit = dataclasses.replace(
            bad_commit, commitment=bad_commit.commitment * GROUP.g % GROUP.p
        )
        dup = make_synthetic_report(
            tenant="ok", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=150, seed=3,
        )
        result = admit_batch([good, bad_commit, dup])
        self.assertFalse(result.accepted)
        self.assertEqual(len(result.failures), 2)
        by_index = {f.index: f.stage for f in result.failures}
        self.assertEqual(by_index[1], STAGE_BIT_PROOFS)
        self.assertEqual(by_index[2], STAGE_DUPLICATE)

    def test_empty_batch_is_rejected(self) -> None:
        result = admit_batch([])
        self.assertFalse(result.accepted)
        self.assertEqual(result.failures[0].stage, STAGE_STRUCTURE)

    def test_non_report_item_is_rejected_at_structure_stage(self) -> None:
        good = make_synthetic_report(
            tenant="ok", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=150, seed=1,
        )
        result = admit_batch([good, "not-a-report"])
        self.assertFalse(result.accepted)
        self.assertEqual(result.failures[0].stage, STAGE_STRUCTURE)
        self.assertEqual(result.failures[0].index, 1)


if __name__ == "__main__":
    unittest.main()
