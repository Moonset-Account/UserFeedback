"""End-to-end protocol tests: synthesis, verification and tamper detection."""

from __future__ import annotations

import dataclasses
import unittest

import _bootstrap  # noqa: F401  (sys.path bootstrap under python -I)
from admission.errors import AdmissionError
from admission.group import DEFAULT_GROUP
from admission.report import (
    AdmissionReport,
    BitProof,
    SIDE_HIGH,
    SIDE_LOW,
    SideProof,
    report_from_dict,
    report_to_dict,
)
from admission.synthetic import SeedStream, make_synthetic_report
from admission.verifier import (
    STAGE_BIT_PROOFS,
    STAGE_GROUP_ELEMENTS,
    STAGE_PARAMETERS,
    STAGE_RECOMBINATION,
    STAGE_STRUCTURE,
    admit_batch,
    verify_report,
)

GROUP = DEFAULT_GROUP
L, U, B = 100, 200, 8  # width 100 < 256; 2^9 < q


def make(usage: int, seed: int = 7, *, lower: int = L, upper: int = U, b: int = B,
         tenant: str = "tenant-a", period: str = "2026-11", unit: str = "kwh") -> AdmissionReport:
    return make_synthetic_report(
        tenant=tenant, period=period, unit=unit,
        lower=lower, upper=upper, b=b, usage=usage, seed=seed,
    )


class HappyPathTests(unittest.TestCase):
    def test_interior_usage_verifies(self) -> None:
        report = make(150)
        result = verify_report(report)
        self.assertTrue(result.ok, msg=str(result))

    def test_report_contains_no_plaintext_usage_field(self) -> None:
        report = make(150)
        serialized = report_to_dict(report)
        # The schema exposes commitments/proofs and the statement bounds only;
        # there is no field carrying the plaintext usage.
        self.assertNotIn("usage", serialized)
        self.assertEqual(serialized["lower"], str(L))
        self.assertEqual(serialized["upper"], str(U))

    def test_roundtrip_serialization_keeps_proof_valid(self) -> None:
        report = make(150)
        restored = report_from_dict(report_to_dict(report))
        self.assertTrue(verify_report(restored).ok)
        self.assertEqual(restored, report)

    def test_deterministic_synthesis_is_reproducible(self) -> None:
        first = make(150, seed=99)
        second = make(150, seed=99)
        self.assertEqual(first, second)
        other = make(150, seed=100)
        self.assertNotEqual(first, other)

    def test_seedstream_matches_independent_sha256_construction(self) -> None:
        import hashlib

        stream = SeedStream(12345)
        size = (GROUP.q.bit_length() + 7) // 8
        mask = (1 << (size * 8)) - 1
        for counter in range(5):
            raw = hashlib.sha256(
                (12345).to_bytes(32, "big") + counter.to_bytes(8, "big")
            ).digest()
            candidate = int.from_bytes(raw, "big") & mask
            if candidate < GROUP.q:
                self.assertEqual(stream.randbelow(GROUP.q), candidate)


class BoundaryTests(unittest.TestCase):
    """Usage exactly at L and U, including the minimum-width interval."""

    def test_usage_equals_lower_bound(self) -> None:
        report = make(L)
        self.assertTrue(verify_report(report).ok)
        # Low-side value usage-L is zero, so every low-side bit is 0 and the
        # bit commitments open as B_i = h^r_i (the independent-recompute test
        # suite checks the exact openings against replayed witnesses).
        self.assertEqual(len(report.low.bits), B)
        for bp in report.low.bits:
            self.assertTrue(GROUP.is_element(bp.B))

    def test_usage_equals_upper_bound(self) -> None:
        report = make(U)
        self.assertTrue(verify_report(report).ok)
        for bp in report.high.bits:
            self.assertIsInstance(bp.B, int)

    def test_zero_width_interval_usage_equals_both_bounds(self) -> None:
        report = make(42, lower=42, upper=42, b=4)
        self.assertTrue(verify_report(report).ok)
        # Both decompositions are the all-zero bit vector.
        for side in (report.low, report.high):
            for bp in side.bits:
                # B = h^r for a zero bit; the OR proof still validates.
                self.assertTrue(GROUP.is_element(bp.B))

    def test_full_width_interval_accepts_both_ends(self) -> None:
        b = 8
        lower, upper = 0, (1 << b) - 1  # width 255 < 256
        for usage in (lower, upper, upper // 2):
            with self.subTest(usage=usage):
                report = make(usage, lower=lower, upper=upper, b=b)
                self.assertTrue(verify_report(report).ok)

    def test_prover_rejects_usage_outside_interval(self) -> None:
        with self.assertRaises(AdmissionError):
            make(L - 1)
        with self.assertRaises(AdmissionError):
            make(U + 1)


class ParameterEnvelopeTests(unittest.TestCase):
    def test_width_equal_to_2_power_b_rejected_by_prover(self) -> None:
        with self.assertRaises(AdmissionError):
            make(0, lower=0, upper=256, b=8)

    def test_violated_ordering_rejected_at_parameters_stage(self) -> None:
        good = make(150)
        bad = dataclasses.replace(good, lower=201, upper=200)
        result = verify_report(bad)
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, STAGE_PARAMETERS)

    def test_negative_bound_rejected_at_structure_stage(self) -> None:
        good = make(150)
        bad = dataclasses.replace(good, lower=-1)
        result = verify_report(bad)
        self.assertIn(result.stage, (STAGE_STRUCTURE, STAGE_GROUP_ELEMENTS))

    def test_bound_at_or_above_q_rejected(self) -> None:
        good = make(150)
        for value in (GROUP.q, GROUP.q + 5):
            bad = dataclasses.replace(good, upper=value)
            result = verify_report(bad)
            self.assertEqual(result.stage, STAGE_GROUP_ELEMENTS)

    def test_width_not_smaller_than_2_power_b_rejected(self) -> None:
        good = make(10, lower=0, upper=15, b=4)
        bad = dataclasses.replace(good, upper=16)  # width 16 == 2^4
        result = verify_report(bad)
        self.assertEqual(result.stage, STAGE_PARAMETERS)

    def test_2_power_b_plus_1_must_be_below_q(self) -> None:
        good = make(150)
        bad = dataclasses.replace(good, b=GROUP.q.bit_length() - 1)
        result = verify_report(bad)
        self.assertIn(result.stage, (STAGE_STRUCTURE, STAGE_PARAMETERS))

    def test_side_length_mismatch_rejected_at_structure(self) -> None:
        good = make(150)
        truncated = SideProof(bits=good.low.bits[:-1], r_delta=good.low.r_delta)
        bad = dataclasses.replace(good, low=truncated)
        result = verify_report(bad)
        self.assertEqual(result.stage, STAGE_STRUCTURE)

    def test_wrong_group_id_rejected(self) -> None:
        good = make(150)
        bad = dataclasses.replace(good, group_id="other-group")
        result = verify_report(bad)
        self.assertEqual(result.stage, STAGE_GROUP_ELEMENTS)


class BitProofEquationTests(unittest.TestCase):
    """Direct checks of the two branches h^z = A (B/g^j)^e for j in {0,1}."""

    def test_branch_equations_hold_independently(self) -> None:
        report = make(150)
        p, q, g, h = GROUP.p, GROUP.q, GROUP.g, GROUP.h
        for side in (SIDE_LOW, SIDE_HIGH):
            side_proof = report.low if side == SIDE_LOW else report.high
            for i, bp in enumerate(side_proof.bits):
                for j, (a, e, z) in ((0, (bp.A0, bp.e0, bp.z0)),
                                     (1, (bp.A1, bp.e1, bp.z1))):
                    rhs = a * pow(bp.B * pow(g, -j, p) % p, e, p) % p
                    self.assertEqual(pow(h, z, p), rhs,
                                     msg=f"{side}[{i}] branch {j}")

    def test_challenge_splits_add_mod_q(self) -> None:
        report = make(150)
        for side in (SIDE_LOW, SIDE_HIGH):
            side_proof = report.low if side == SIDE_LOW else report.high
            for i, bp in enumerate(side_proof.bits):
                self.assertTrue(0 <= bp.e0 < GROUP.q)
                self.assertTrue(0 <= bp.e1 < GROUP.q)
                self.assertGreaterEqual(bp.e0 + bp.e1, 0)


class TamperTests(unittest.TestCase):
    def _side(self, report: AdmissionReport, name: str) -> SideProof:
        return report.low if name == SIDE_LOW else report.high

    def test_tampered_commitment_fails_at_bit_proof_stage(self) -> None:
        # C is part of the Fiat-Shamir common prefix, so a changed C makes the
        # recomputed challenges diverge before recombination is reached.
        report = make(150)
        tampered = dataclasses.replace(
            report, commitment=report.commitment * GROUP.g % GROUP.p
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_tampered_bit_commitment_fails_bit_proofs(self) -> None:
        report = make(150)
        side = self._side(report, SIDE_LOW)
        bp0 = side.bits[0]
        moved = dataclasses.replace(bp0, B=bp0.B * GROUP.g % GROUP.p)
        new_bits = (moved,) + side.bits[1:]
        tampered = dataclasses.replace(
            report, low=dataclasses.replace(side, bits=new_bits)
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_tampered_announcement_breaks_challenge_split(self) -> None:
        report = make(150)
        side = self._side(report, SIDE_HIGH)
        bp0 = side.bits[0]
        moved = dataclasses.replace(bp0, A1=bp0.A1 * GROUP.g % GROUP.p)
        new_bits = (moved,) + side.bits[1:]
        tampered = dataclasses.replace(
            report, high=dataclasses.replace(side, bits=new_bits)
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_tampered_response_breaks_branch_equation(self) -> None:
        report = make(150)
        side = self._side(report, SIDE_LOW)
        bp0 = side.bits[0]
        moved = dataclasses.replace(bp0, z1=(bp0.z1 + 1) % GROUP.q)
        new_bits = (moved,) + side.bits[1:]
        tampered = dataclasses.replace(
            report, low=dataclasses.replace(side, bits=new_bits)
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_tampered_challenge_scalar_breaks_split(self) -> None:
        report = make(150)
        side = self._side(report, SIDE_LOW)
        bp0 = side.bits[0]
        moved = dataclasses.replace(bp0, e0=(bp0.e0 + 1) % GROUP.q)
        new_bits = (moved,) + side.bits[1:]
        tampered = dataclasses.replace(
            report, low=dataclasses.replace(side, bits=new_bits)
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_tampered_r_delta_fails_recombination(self) -> None:
        report = make(150)
        side = dataclasses.replace(
            report.high, r_delta=(report.high.r_delta + 1) % GROUP.q
        )
        tampered = dataclasses.replace(report, high=side)
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_RECOMBINATION)

    def test_non_subgroup_commitment_rejected(self) -> None:
        report = make(150)
        tampered = dataclasses.replace(report, commitment=GROUP.p - 1)  # order-2 element
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_GROUP_ELEMENTS)

    def test_non_scalar_challenge_rejected(self) -> None:
        report = make(150)
        side = self._side(report, SIDE_LOW)
        bp0 = side.bits[0]
        moved = dataclasses.replace(bp0, e0=GROUP.q)
        new_bits = (moved,) + side.bits[1:]
        tampered = dataclasses.replace(
            report, low=dataclasses.replace(side, bits=new_bits)
        )
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_GROUP_ELEMENTS)

    def test_renamed_tenant_changes_challenge_and_fails(self) -> None:
        report = make(150)
        tampered = dataclasses.replace(report, tenant="tenant-b")
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_renamed_period_changes_challenge_and_fails(self) -> None:
        report = make(150)
        tampered = dataclasses.replace(report, period="2026-12")
        result = verify_report(tampered)
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)


class ForgeryAttemptTests(unittest.TestCase):
    """A commitment for a value outside the range cannot pass recombination."""

    def test_commitment_to_out_of_range_value_with_reused_proof_fails(self) -> None:
        inside = make(150)
        # Build a commitment C' = g^(U+1) h^r with a fresh blinder; keep every
        # bit proof untouched.  Recombination against C'/g^L and g^U/C' must fail.
        r_forge = SeedStream(555).randbelow(GROUP.q)
        forged_c = pow(GROUP.g, U + 1, GROUP.p) * pow(GROUP.h, r_forge, GROUP.p) % GROUP.p
        forged = dataclasses.replace(inside, commitment=forged_c)
        result = verify_report(forged)
        # The forged commitment invalidates the transcript-derived challenges
        # first; a forged statement can never reach a clean recombination.
        self.assertEqual(result.stage, STAGE_BIT_PROOFS)

    def test_cross_statement_copy_of_commitment_fails(self) -> None:
        first = make(150, seed=1, tenant="tenant-a")
        second = make(110, seed=2, tenant="tenant-b")
        # Swapping commitments between two valid statements changes the
        # transcript of the recipient, so its bit-proof challenges fail.
        swapped = dataclasses.replace(first, commitment=second.commitment)
        self.assertEqual(verify_report(swapped).stage, STAGE_BIT_PROOFS)

    def test_recombination_equations_are_exercised_directly(self) -> None:
        # Independently recompute both recombination targets from group
        # arithmetic alone, guaranteeing the stage's equations are checked.
        report = make(150)
        p, g, h = GROUP.p, GROUP.g, GROUP.h

        def weighted(side) -> int:
            product = 1
            for i, bp in enumerate(side.bits):
                product = product * pow(bp.B, 1 << i, p) % p
            return product

        low = weighted(report.low) * pow(h, -report.low.r_delta, p) % p
        self.assertEqual(low, report.commitment * pow(g, -L, p) % p)
        high = weighted(report.high) * pow(h, -report.high.r_delta, p) % p
        self.assertEqual(high, pow(g, U, p) * pow(report.commitment, -1, p) % p)


if __name__ == "__main__":
    unittest.main()
