"""Report data structures and canonical transcript encoding.

A :class:`AdmissionReport` carries exactly what the audit side may see:

* the tenant identifier, billing period and measurement unit (already
  signature-verified by the upstream ingestion layer);
* the closed interval ``[L, U]`` and the Pedersen commitment ``C``;
* two sides of bit proofs (usage - L and U - usage);
* the two blind-factor differences that bind the bit commitments back to ``C``.

No plaintext usage value is present anywhere in a report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from admission.group import GROUP_ID, Group

SIDE_LOW = "low"   # proves usage - L >= 0, i.e. usage >= L
SIDE_HIGH = "high"  # proves U - usage >= 0, i.e. usage <= U
SIDES = (SIDE_LOW, SIDE_HIGH)


@dataclass(frozen=True)
class BitProof:
    """OR Sigma proof for one bit of one decomposition.

    For ``j in (0, 1)`` the verifier checks
    ``h^z_j == A_j * (B / g^j)^e_j`` and requires ``e_0 + e_1 == e`` (mod q),
    where ``e`` is the Fiat-Shamir challenge for this exact bit.
    """

    B: int   # Pedersen bit commitment B = g^bit * h^r
    A0: int  # first-announcement for branch j = 0
    A1: int  # first-announcement for branch j = 1
    e0: int  # challenge of branch j = 0
    e1: int  # challenge of branch j = 1
    z0: int  # response of branch j = 0
    z1: int  # response of branch j = 1


@dataclass(frozen=True)
class SideProof:
    """All bit proofs of one side plus the blind-factor difference."""

    bits: tuple[BitProof, ...]
    # Weighted blind-factor difference Σ_j 2^j r_j + s*r_global (mod q),
    # with s = -1 on the low side and s = +1 on the high side.  The verifier
    # divides the weighted product of B's by h^r_delta and compares it with
    # C/g^L (low) respectively g^U/C (high).
    r_delta: int

    def __post_init__(self) -> None:
        if not self.bits:
            raise ValueError("SideProof requires at least one bit")


@dataclass(frozen=True)
class AdmissionReport:
    """One tenant/period/unit admission submission (no plaintext usage)."""

    tenant: str
    period: str
    unit: str
    lower: int       # L
    upper: int       # U
    b: int           # number of bit commitments per side
    commitment: int  # C = g^usage * h^r
    low: SideProof   # bit decomposition of usage - L
    high: SideProof  # bit decomposition of U - usage
    group_id: str = field(default=GROUP_ID)

    def key(self) -> tuple[str, str, str]:
        """Duplicate-detection key: same tenant/period/unit is a repeat report."""
        return (self.tenant, self.period, self.unit)


# ---------------------------------------------------------------------------
# Canonical encoding
# ---------------------------------------------------------------------------

def _feed(buf: bytearray, tag: bytes, raw: bytes) -> None:
    """Append one length-prefixed, domain-tagged field to the transcript."""
    buf += tag
    buf += len(raw).to_bytes(4, "big")
    buf += raw


def _feed_int(buf: bytearray, tag: bytes, value: int, length: int) -> None:
    _feed(buf, tag, int(value).to_bytes(length, "big"))


def _feed_str(buf: bytearray, tag: bytes, value: str) -> None:
    _feed(buf, tag, value.encode("utf-8"))


def encode_common_prefix(report: AdmissionReport, group: Group) -> bytes:
    """Encode tenant, period, unit, L, U, C and all bit commitments.

    Both per-bit challenges and the batch receipt hash bind to this prefix,
    so any tampering with the statement or any commitment is detected.
    """
    buf = bytearray()
    _feed_str(buf, b"tenant", report.tenant)
    _feed_str(buf, b"period", report.period)
    _feed_str(buf, b"unit", report.unit)
    _feed_int(buf, b"L", report.lower, group.int_len)
    _feed_int(buf, b"U", report.upper, group.int_len)
    _feed_int(buf, b"C", report.commitment, group.elem_len)
    for side_name in SIDES:
        side = report.low if side_name == SIDE_LOW else report.high
        _feed_str(buf, b"side", side_name)
        for j, bp in enumerate(side.bits):
            _feed_int(buf, b"B", bp.B, group.elem_len)
    return bytes(buf)


def encode_bit_challenge(
    report: AdmissionReport,
    group: Group,
    side_name: str,
    index: int,
    bit_proof: BitProof,
) -> bytes:
    """Full transcript of one per-bit Fiat-Shamir challenge.

    Includes the common prefix, the side label, the bit index and the two
    announcements A0, A1 — matching the statement of the task.
    """
    buf = bytearray(encode_common_prefix(report, group))
    _feed_str(buf, b"challenge-side", side_name)
    _feed_int(buf, b"index", index, 4)
    _feed_int(buf, b"A0", bit_proof.A0, group.elem_len)
    _feed_int(buf, b"A1", bit_proof.A1, group.elem_len)
    return bytes(buf)


def encode_receipt_payload(reports: list[AdmissionReport], group: Group) -> bytes:
    """Canonical payload hashed to produce the local admission receipt."""
    buf = bytearray()
    _feed(buf, b"receipt-label", b"admission/receipt/v1")
    _feed_int(buf, b"count", len(reports), 4)
    for report in reports:
        buf += encode_common_prefix(report, group)
        for side_name in SIDES:
            side = report.low if side_name == SIDE_LOW else report.high
            _feed_str(buf, b"receipt-side", side_name)
            for j, bp in enumerate(side.bits):
                _feed_int(buf, b"A0", bp.A0, group.elem_len)
                _feed_int(buf, b"A1", bp.A1, group.elem_len)
                _feed_int(buf, b"e0", bp.e0, group.int_len)
                _feed_int(buf, b"e1", bp.e1, group.int_len)
                _feed_int(buf, b"z0", bp.z0, group.int_len)
                _feed_int(buf, b"z1", bp.z1, group.int_len)
            _feed_int(buf, b"r_delta", side.r_delta, group.int_len)
    return bytes(buf)


@dataclass(frozen=True)
class Receipt:
    """Local admission receipt issued only when every batch report passes."""

    receipt_id: str
    group_id: str
    count: int
    accepted_keys: tuple[tuple[str, str, str], ...]
    payload_hash_hex: str


@dataclass(frozen=True)
class BatchResult:
    """Outcome of a batch: either a receipt or the per-report failure records."""

    accepted: bool
    receipt: Receipt | None
    failures: tuple["FailureRecord", ...]


@dataclass(frozen=True)
class FailureRecord:
    """One rejected report with the verification stage that rejected it."""

    tenant: str
    period: str
    unit: str
    stage: str
    detail: str
    index: int


def report_to_dict(report: AdmissionReport) -> dict[str, Any]:
    """JSON-friendly serialization (ints as decimal strings stay exact)."""
    def side_dict(side: SideProof) -> dict[str, Any]:
        return {
            "r_delta": str(side.r_delta),
            "bits": [
                {k: str(getattr(bp, k)) for k in ("B", "A0", "A1", "e0", "e1", "z0", "z1")}
                for bp in side.bits
            ],
        }

    return {
        "tenant": report.tenant,
        "period": report.period,
        "unit": report.unit,
        "lower": str(report.lower),
        "upper": str(report.upper),
        "b": report.b,
        "commitment": str(report.commitment),
        "group_id": report.group_id,
        "low": side_dict(report.low),
        "high": side_dict(report.high),
    }


def report_from_dict(data: dict[str, Any]) -> AdmissionReport:
    """Inverse of :func:`report_to_dict`; structure validation lives in the verifier."""
    def side_dict_in(d: dict[str, Any]) -> SideProof:
        return SideProof(
            r_delta=int(d["r_delta"]),
            bits=tuple(
                BitProof(**{k: int(b[k]) for k in ("B", "A0", "A1", "e0", "e1", "z0", "z1")})
                for b in d["bits"]
            ),
        )

    return AdmissionReport(
        tenant=str(data["tenant"]),
        period=str(data["period"]),
        unit=str(data["unit"]),
        lower=int(data["lower"]),
        upper=int(data["upper"]),
        b=int(data["b"]),
        commitment=int(data["commitment"]),
        low=side_dict_in(data["low"]),
        high=side_dict_in(data["high"]),
        group_id=str(data.get("group_id", GROUP_ID)),
    )
