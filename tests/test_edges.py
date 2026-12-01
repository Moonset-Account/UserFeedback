"""Extra edge and interleaving tests around the b-bit envelope."""

from __future__ import annotations

import dataclasses
import unittest

import _bootstrap  # noqa: F401  (sys.path bootstrap under python -I)
from admission.errors import AdmissionError
from admission.group import DEFAULT_GROUP
from admission.synthetic import make_synthetic_report
from admission.verifier import (
    STAGE_BIT_PROOFS,
    STAGE_DUPLICATE,
    STAGE_PARAMETERS,
    admit_batch,
    verify_report,
)

GROUP = DEFAULT_GROUP


class SmallBTests(unittest.TestCase):
    def test_b_one_accepts_width_zero_and_one(self) -> None:
        # width 0 < 2^1 and width 1 < 2^1 both hold.
        for width in (0, 1):
            with self.subTest(width=width):
                report = make_synthetic_report(
                    tenant="t", period=f"p{width}", unit="u",
                    lower=5, upper=5 + width, b=1, usage=5, seed=11 + width,
                )
                self.assertTrue(verify_report(report).ok)
                self.assertEqual(len(report.low.bits), 1)

        # width 2 == 2^1 violates width < 2^b and must be refused.
        with self.assertRaises(AdmissionError):
            make_synthetic_report(
                tenant="t", period="p2", unit="u",
                lower=5, upper=7, b=1, usage=5, seed=13,
            )

    def test_b_one_tampered_single_bit_is_caught(self) -> None:
        report = make_synthetic_report(
            tenant="t", period="p", unit="u",
            lower=5, upper=5, b=1, usage=5, seed=13,
        )
        bp = report.low.bits[0]
        moved = dataclasses.replace(bp, z0=(bp.z0 + 1) % GROUP.q)
        tampered = dataclasses.replace(
            report,
            low=dataclasses.replace(report.low, bits=(moved,)),
        )
        self.assertEqual(verify_report(tampered).stage, STAGE_BIT_PROOFS)


class EnvelopeBoundaryTests(unittest.TestCase):
    def test_two_power_b_plus_one_equalling_q_boundary(self) -> None:
        # Largest b that still satisfies 2^(b+1) < q for the 256-bit order.
        max_b = GROUP.q.bit_length() - 2  # 2^(b+1) has at most 256 bits -> < q
        self.assertTrue((1 << (max_b + 1)) < GROUP.q)
        self.assertFalse((1 << (max_b + 2)) < GROUP.q)

        good = make_synthetic_report(
            tenant="t", period="p", unit="u",
            lower=0, upper=1, b=max_b, usage=1, seed=21,
        )
        self.assertTrue(verify_report(good).ok)

        # b = bit_length(q)-1 cannot satisfy 2^(b+1) < q; the structure stage
        # rejects it via the bit-length pre-check before modulus arithmetic.
        bad = dataclasses.replace(good, b=max_b + 1)
        result = verify_report(bad)
        self.assertIn(result.stage, ("structure", STAGE_PARAMETERS))

    def test_l_equals_u_equals_zero(self) -> None:
        report = make_synthetic_report(
            tenant="t", period="p", unit="u",
            lower=0, upper=0, b=2, usage=0, seed=31,
        )
        self.assertTrue(verify_report(report).ok)

    def test_u_at_q_minus_one_rejected_by_prover_for_any_below_q_usage(self) -> None:
        # A well-formed statement with U = q-1 cannot fit 2^(b+1) < q and
        # width < 2^b simultaneously for small b; verify the verifier-side
        # parameter gate independently.
        report = make_synthetic_report(
            tenant="t", period="p", unit="u",
            lower=0, upper=2, b=4, usage=1, seed=32,
        )
        bumped = dataclasses.replace(report, upper=GROUP.q - 1)
        result = verify_report(bumped)
        self.assertEqual(result.stage, STAGE_PARAMETERS)


class InterleavingTests(unittest.TestCase):
    def test_many_tenants_same_period_different_units_interleave(self) -> None:
        reports = []
        units = ("kwh", "gb", "requests")
        for tenant_idx in range(4):
            for unit in units:
                reports.append(
                    make_synthetic_report(
                        tenant=f"tenant-{tenant_idx}",
                        period="2026-11",
                        unit=unit,
                        lower=0,
                        upper=100,
                        b=8,
                        usage=(tenant_idx * 7 + len(unit)) % 101,
                        seed=1000 + tenant_idx * 10 + len(unit),
                    )
                )
        result = admit_batch(reports)
        self.assertTrue(result.accepted, msg=str(result.failures))
        self.assertEqual(result.receipt.count, len(reports))

    def test_duplicate_detection_uses_all_three_key_fields(self) -> None:
        base_kwargs = dict(lower=0, upper=10, b=4, usage=5)
        a = make_synthetic_report(tenant="t", period="p", unit="u", seed=1, **base_kwargs)
        # Same tenant and period, different unit: distinct.
        b1 = make_synthetic_report(tenant="t", period="p", unit="v", seed=2, **base_kwargs)
        # Same tenant and unit, different period: distinct.
        b2 = make_synthetic_report(tenant="t", period="q", unit="u", seed=3, **base_kwargs)
        # Exact key repeat: duplicate.
        dup = make_synthetic_report(tenant="t", period="p", unit="u", seed=4, **base_kwargs)
        result = admit_batch([a, b1, b2, dup])
        self.assertFalse(result.accepted)
        self.assertEqual([f.index for f in result.failures], [3])
        self.assertEqual(result.failures[0].stage, STAGE_DUPLICATE)

    def test_batch_with_two_duplicates_records_both(self) -> None:
        kwargs = dict(lower=0, upper=10, b=4, usage=5)
        r1 = make_synthetic_report(tenant="x", period="p", unit="u", seed=1, **kwargs)
        r1_dup = make_synthetic_report(tenant="x", period="p", unit="u", seed=2, **kwargs)
        r2 = make_synthetic_report(tenant="y", period="p", unit="u", seed=3, **kwargs)
        r2_dup = make_synthetic_report(tenant="y", period="p", unit="u", seed=4, **kwargs)
        result = admit_batch([r1, r1_dup, r2, r2_dup])
        self.assertEqual(sorted(f.index for f in result.failures), [1, 3])
        self.assertTrue(all(f.stage == STAGE_DUPLICATE for f in result.failures))


if __name__ == "__main__":
    unittest.main()
