"""Verifier side: offline admission checks with explicit failure stages."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from admission.group import DEFAULT_GROUP, Group
from admission.report import (
    AdmissionReport,
    BatchResult,
    FailureRecord,
    Receipt,
    SIDE_LOW,
    SIDES,
    SideProof,
    encode_bit_challenge,
    encode_receipt_payload,
)

# Verification stage labels — every failure record names one of these.
STAGE_STRUCTURE = "structure"          # report shape, types, side lengths
STAGE_GROUP_ELEMENTS = "group_elements"  # subgroup membership of all elements
STAGE_PARAMETERS = "parameters"        # 0<=L<=U<q, width < 2^b, 2^(b+1) < q
STAGE_BIT_PROOFS = "bit_proofs"        # OR equations and challenge splits
STAGE_RECOMBINATION = "recombination"  # weighted B products vs C/g^L, g^U/C
STAGE_DUPLICATE = "duplicate"          # repeated tenant/period/unit in batch


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    stage: str | None = None
    detail: str | None = None


def _fail(stage: str, detail: str) -> VerificationResult:
    return VerificationResult(ok=False, stage=stage, detail=detail)


def _check_structure(report: AdmissionReport, group: Group) -> VerificationResult:
    stage = STAGE_STRUCTURE
    for name in ("tenant", "period", "unit"):
        value = getattr(report, name)
        if not isinstance(value, str) or not value:
            return _fail(stage, f"{name} must be a non-empty string")
    for name in ("lower", "upper", "b", "commitment"):
        value = getattr(report, name)
        if not isinstance(value, int) or isinstance(value, bool):
            return _fail(stage, f"{name} must be an integer")
    if report.b < 1:
        return _fail(stage, "b must be at least 1")
    # Plain integer range checks that do not depend on the group modulus.
    if report.lower < 0 or report.upper < 0:
        return _fail(stage, "bounds must be non-negative")
    if report.b >= group.q.bit_length():
        return _fail(stage, "b is too large for the group order")
    if not isinstance(report.low, SideProof) or not isinstance(report.high, SideProof):
        return _fail(stage, "low/high must be SideProof instances")
    for side_name in SIDES:
        side = report.low if side_name == SIDE_LOW else report.high
        if len(side.bits) != report.b:
            return _fail(stage, f"side {side_name} has {len(side.bits)} bits, expected {report.b}")
        for i, bp in enumerate(side.bits):
            fields = ("B", "A0", "A1", "e0", "e1", "z0", "z1")
            for fname in fields:
                fv = getattr(bp, fname)
                if not isinstance(fv, int) or isinstance(fv, bool):
                    return _fail(stage, f"{side_name}[{i}].{fname} must be an integer")
        if not isinstance(side.r_delta, int) or isinstance(side.r_delta, bool):
            return _fail(stage, f"side {side_name}.r_delta must be an integer")
    return VerificationResult(ok=True)


def _check_group_elements(report: AdmissionReport, group: Group) -> VerificationResult:
    stage = STAGE_GROUP_ELEMENTS
    if report.group_id != group.group_id:
        return _fail(stage, f"group_id {report.group_id!r} does not match {group.group_id!r}")
    if not group.is_element(report.commitment):
        return _fail(stage, "commitment C is not a member of the order-q subgroup")
    for side_name in SIDES:
        side = report.low if side_name == SIDE_LOW else report.high
        for i, bp in enumerate(side.bits):
            for fname in ("B", "A0", "A1"):
                if not group.is_element(getattr(bp, fname)):
                    return _fail(stage, f"{side_name}[{i}].{fname} is not a subgroup element")
            for fname in ("e0", "e1", "z0", "z1"):
                if not group.is_scalar(getattr(bp, fname)):
                    return _fail(stage, f"{side_name}[{i}].{fname} is not in Z_q")
        if not group.is_scalar(side.r_delta):
            return _fail(stage, f"side {side_name}.r_delta is not in Z_q")
    for fname in ("lower", "upper"):
        if not group.is_scalar(getattr(report, fname)):
            return _fail(stage, f"{fname} is not in Z_q")
    return VerificationResult(ok=True)


def _check_parameters(report: AdmissionReport, group: Group) -> VerificationResult:
    stage = STAGE_PARAMETERS
    l, u, b = report.lower, report.upper, report.b
    if not (0 <= l <= u < group.q):
        return _fail(stage, "require 0 <= L <= U < q")
    if (u - l) >= (1 << b):
        return _fail(stage, "interval width U-L must be smaller than 2^b")
    if (1 << (b + 1)) >= group.q:
        return _fail(stage, "require 2^(b+1) < q to rule out modular wraparound")
    return VerificationResult(ok=True)


def _check_bit_proofs(report: AdmissionReport, group: Group) -> VerificationResult:
    stage = STAGE_BIT_PROOFS
    p, q, g, h = group.p, group.q, group.g, group.h
    for side_name in SIDES:
        side = report.low if side_name == SIDE_LOW else report.high
        for i, bp in enumerate(side.bits):
            # Fiat-Shamir challenge over the full statement and both A's.
            transcript = encode_bit_challenge(report, group, side_name, i, bp)
            expected_e = group.hash_challenge(transcript)
            if (bp.e0 + bp.e1) % q != expected_e:
                return _fail(stage, f"{side_name}[{i}]: e0 + e1 != Fiat-Shamir challenge")
            for j, (a_j, e_j, z_j) in ((0, (bp.A0, bp.e0, bp.z0)),
                                       (1, (bp.A1, bp.e1, bp.z1))):
                # h^z == A * (B / g^j)^e
                rhs_base = (bp.B * pow(g, -j, p)) % p
                rhs = (a_j * pow(rhs_base, e_j, p)) % p
                if pow(h, z_j, p) != rhs:
                    return _fail(
                        stage,
                        f"{side_name}[{i}] branch j={j}: h^z != A*(B/g^j)^e",
                    )
    return VerificationResult(ok=True)


def _check_recombination(report: AdmissionReport, group: Group) -> VerificationResult:
    stage = STAGE_RECOMBINATION
    p, g, h = group.p, group.g, group.h

    def recombine(side: SideProof) -> int:
        product = 1
        for i, bp in enumerate(side.bits):
            product = (product * pow(bp.B, 1 << i, p)) % p
        return product

    low_product = recombine(report.low)
    high_product = recombine(report.high)

    # Low side.  Algebra of the weighted product:
    #   Π_j B_j^(2^j) = g^(usage-L) h^(Σ_j 2^j r_j)
    # with r_delta_low = Σ_j 2^j r_j - r, so dividing by h^r_delta leaves
    #   g^(usage-L) h^r = C / g^L.
    c_over_gl = report.commitment * pow(g, -report.lower, p) % p
    unblinded_low = low_product * pow(h, -report.low.r_delta, p) % p
    if unblinded_low != c_over_gl:
        return _fail(stage, "low-side recombination does not match C/g^L")

    # High side: r_delta_high = Σ_j 2^j r'_j + r, hence
    #   Π_j B'_j^(2^j) / h^r_delta_high
    #     = g^(U-usage) h^-r = g^U / C.
    gu_over_c = pow(g, report.upper, p) * pow(report.commitment, -1, p) % p
    unblinded_high = high_product * pow(h, -report.high.r_delta, p) % p
    if unblinded_high != gu_over_c:
        return _fail(stage, "high-side recombination does not match g^U/C")
    return VerificationResult(ok=True)


def verify_report(report: AdmissionReport, group: Group = DEFAULT_GROUP) -> VerificationResult:
    """Run all per-report stages in order and return the first failure."""
    for check in (
        lambda r: _check_structure(r, group),
        lambda r: _check_group_elements(r, group),
        lambda r: _check_parameters(r, group),
        lambda r: _check_bit_proofs(r, group),
        lambda r: _check_recombination(r, group),
    ):
        result = check(report)
        if not result.ok:
            return result
    return VerificationResult(ok=True)


def admit_batch(
    reports: list[AdmissionReport],
    group: Group = DEFAULT_GROUP,
) -> BatchResult:
    """Verify a whole batch; issue a receipt only when every report passes.

    Failure records preserve the original batch index and name the rejecting
    stage.  Duplicate ``(tenant, period, unit)`` keys are rejected at the
    ``duplicate`` stage even if every individual proof is valid.
    """
    if not isinstance(reports, list) or not reports:
        return BatchResult(
            accepted=False,
            receipt=None,
            failures=(FailureRecord("", "", "", STAGE_STRUCTURE, "empty or non-list batch", -1),),
        )

    failures: list[FailureRecord] = []
    seen: dict[tuple[str, str, str], int] = {}
    for idx, report in enumerate(reports):
        if not isinstance(report, AdmissionReport):
            failures.append(FailureRecord("", "", "", STAGE_STRUCTURE,
                                          "batch item is not an AdmissionReport", idx))
            continue
        key = report.key()
        if key in seen:
            failures.append(FailureRecord(
                report.tenant, report.period, report.unit,
                STAGE_DUPLICATE,
                f"duplicate of batch index {seen[key]}", idx,
            ))
            continue
        seen[key] = idx

        result = verify_report(report, group)
        if not result.ok:
            failures.append(FailureRecord(
                report.tenant, report.period, report.unit,
                result.stage or STAGE_STRUCTURE, result.detail or "rejected", idx,
            ))

    if failures:
        return BatchResult(accepted=False, receipt=None, failures=tuple(failures))

    payload = encode_receipt_payload(reports, group)
    payload_hash = hashlib.sha256(payload).digest()
    receipt_id = hashlib.sha256(b"admission/receipt-id/v1" + payload_hash).hexdigest()
    receipt = Receipt(
        receipt_id=receipt_id,
        group_id=group.group_id,
        count=len(reports),
        accepted_keys=tuple(r.key() for r in reports),
        payload_hash_hex=payload_hash.hex(),
    )
    return BatchResult(accepted=True, receipt=receipt, failures=())
