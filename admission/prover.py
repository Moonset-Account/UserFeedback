"""Prover side: construct bit-OR Sigma proofs from a plaintext usage value.

The prover knows the plaintext ``usage`` and the global commitment blinding
factor ``r`` with ``C = g^usage h^r``.  For each side it decomposes the
relevant non-negative integer into exactly ``b`` bits, commits every bit with
an independent Pedersen blinding factor and runs the OR Sigma protocol of
Santis-Crescenizi-Persiano-Yung style: one branch is simulated, the other is
honest, and the two branch challenges add up to the Fiat-Shamir challenge
derived from the full statement transcript.

Nothing in this module is needed by the verifier; the verifier only sees the
serialized :class:`AdmissionReport`.
"""

from __future__ import annotations

import secrets
from typing import Callable

from admission.errors import AdmissionError
from admission.group import DEFAULT_GROUP, Group
from admission.report import (
    AdmissionReport,
    BitProof,
    SIDE_HIGH,
    SIDE_LOW,
    SideProof,
    encode_bit_challenge,
)

Rng = Callable[[int], int]


def _check_int(name: str, value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise AdmissionError(f"{name} must be an integer")
    return value


def prove_bit(
    group: Group,
    bit: int,
    r_bit: int,
    rng: Rng,
    challenge_for: Callable[[int, int], int],
) -> BitProof:
    """Prove knowledge of opening of ``B = g^bit h^r_bit`` with bit in {0, 1}.

    ``challenge_for(a0, a1)`` returns the Fiat-Shamir challenge once the two
    announcements have been fixed.
    """
    if bit not in (0, 1):
        raise AdmissionError("bit decomposition produced a value outside {0, 1}")
    p, q, g, h = group.p, group.q, group.g, group.h

    B = (pow(g, bit, p) * pow(h, r_bit, p)) % p

    # Index of the simulated branch and the honest branch.
    j_sim = 1 - bit
    j_real = bit

    # Simulated branch: pick (e_sim, z_sim) freely, derive A_sim.
    e_sim = rng(q)
    z_sim = rng(q)
    base_sim = (B * pow(g, -j_sim, p)) % p
    a_sim = (pow(h, z_sim, p) * pow(base_sim, -e_sim, p)) % p

    # Honest branch: random announcement nonce t, A_real = h^t.
    t = rng(q)
    a_real = pow(h, t, p)

    a0, a1 = (a_real, a_sim) if j_real == 0 else (a_sim, a_real)
    e = challenge_for(a0, a1)

    e_real = (e - e_sim) % q
    z_real = (t + e_real * r_bit) % q

    e0, e1 = (e_real, e_sim) if j_real == 0 else (e_sim, e_real)
    z0, z1 = (z_real, z_sim) if j_real == 0 else (z_sim, z_real)
    return BitProof(B=B, A0=a0, A1=a1, e0=e0, e1=e1, z0=z0, z1=z1)


def _decompose(value: int, b: int) -> list[int]:
    if value < 0 or value >= (1 << b):
        raise AdmissionError("decomposition value does not fit in b bits")
    return [(value >> i) & 1 for i in range(b)]


def prove_usage(
    *,
    tenant: str,
    period: str,
    unit: str,
    lower: int,
    upper: int,
    b: int,
    usage: int,
    r_commitment: int | None = None,
    rng: Rng = secrets.randbelow,
    group: Group = DEFAULT_GROUP,
) -> AdmissionReport:
    """Build a complete admission report for ``usage in [lower, upper]``.

    ``r_commitment`` may be supplied for reproducible synthesis; otherwise a
    fresh scalar is drawn from ``rng``.  The same ``rng`` feeds every
    blinding factor, announcement nonce and simulated challenge.
    """
    lower = _check_int("lower", lower)
    upper = _check_int("upper", upper)
    usage = _check_int("usage", usage)
    b = _check_int("b", b)

    for name, text in (("tenant", tenant), ("period", period), ("unit", unit)):
        if not isinstance(text, str) or not text:
            raise AdmissionError(f"{name} must be a non-empty string")
    if b < 1:
        raise AdmissionError("b must be at least 1")
    if not (0 <= lower <= upper < group.q):
        raise AdmissionError("require 0 <= L <= U < q")
    if not (0 <= usage < group.q):
        raise AdmissionError("usage must be in [0, q-1]")
    if not (lower <= usage <= upper):
        raise AdmissionError("usage is outside the claimed interval [L, U]")
    if upper - lower >= (1 << b):
        raise AdmissionError("interval width U-L must be smaller than 2^b")
    if (1 << (b + 1)) >= group.q:
        raise AdmissionError("require 2^(b+1) < q to rule out modular wraparound")
    if r_commitment is not None and not group.is_scalar(r_commitment):
        raise AdmissionError("r_commitment must be in Z_q")

    p, q, g, h = group.p, group.q, group.g, group.h
    r_global = rng(q) if r_commitment is None else r_commitment
    commitment = (pow(g, usage, p) * pow(h, r_global, p)) % p

    low_value = usage - lower
    high_value = upper - usage
    low_bits = _decompose(low_value, b)
    high_bits = _decompose(high_value, b)

    # Blinding factors per bit, per side.
    low_r = [rng(q) for _ in range(b)]
    high_r = [rng(q) for _ in range(b)]

    # A stub report carrying only the real B values is enough to build the
    # common-prefix transcript; per-bit A0/A1 are passed explicitly.
    def stub_report(bit_commitments: dict[tuple[str, int], int]) -> AdmissionReport:
        def stub_side(side_name: str) -> SideProof:
            return SideProof(
                r_delta=0,
                bits=tuple(
                    BitProof(B=bit_commitments[(side_name, i)], A0=0, A1=1, e0=0, e1=0, z0=0, z1=0)
                    for i in range(b)
                ),
            )

        return AdmissionReport(
            tenant=tenant,
            period=period,
            unit=unit,
            lower=lower,
            upper=upper,
            b=b,
            commitment=commitment,
            low=stub_side(SIDE_LOW),
            high=stub_side(SIDE_HIGH),
        )

    def build_side(side_name: str, bits: list[int], rs: list[int], r_sign: int) -> SideProof:
        commitments = {(side_name, i): (pow(g, bits[i], p) * pow(h, rs[i], p)) % p
                       for i in range(b)}
        # Common prefix needs B values of both sides in canonical order.
        all_commitments = dict(commitments)
        if side_name == SIDE_LOW:
            other = SIDE_HIGH
            other_rs = high_r
            other_bits = high_bits
        else:
            other = SIDE_LOW
            other_rs = low_r
            other_bits = low_bits
        for i in range(b):
            all_commitments[(other, i)] = (pow(g, other_bits[i], p) * pow(h, other_rs[i], p)) % p
        skeleton = stub_report(all_commitments)

        proven: list[BitProof] = []
        for i, bit in enumerate(bits):
            def challenge_for(a0: int, a1: int, _i: int = i) -> int:
                stub_bp = BitProof(
                    B=commitments[(side_name, _i)], A0=a0, A1=a1,
                    e0=0, e1=0, z0=0, z1=0,
                )
                transcript = encode_bit_challenge(skeleton, group, side_name, _i, stub_bp)
                return group.hash_challenge(transcript)

            proven.append(prove_bit(group, bit, rs[i], rng, challenge_for))

        # Weighted blind-factor difference carried with the proof:
        #   r_delta = Σ_j 2^j r_j + r_sign * r_global (mod q).
        # The weighted blinder sum appears because every B_j is raised to 2^j
        # during recombination.  The low side uses r_sign = -1 so that
        # product / h^r_delta = g^(usage-L) h^r = C/g^L; the high side uses
        # r_sign = +1 so that product / h^r_delta = g^(U-usage) h^-r = g^U/C.
        weighted_blind = sum((1 << i) * rs[i] for i in range(b)) % q
        r_delta = (weighted_blind + r_sign * r_global) % q
        return SideProof(bits=tuple(proven), r_delta=r_delta)

    low_side = build_side(SIDE_LOW, low_bits, low_r, -1)
    high_side = build_side(SIDE_HIGH, high_bits, high_r, +1)

    return AdmissionReport(
        tenant=tenant,
        period=period,
        unit=unit,
        lower=lower,
        upper=upper,
        b=b,
        commitment=commitment,
        low=low_side,
        high=high_side,
    )
