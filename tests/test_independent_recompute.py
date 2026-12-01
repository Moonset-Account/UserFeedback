"""Independent recomputation tests using only synthetic witnesses.

These tests deliberately do not call :func:`verify_report`.  Instead they
replay the documented deterministic stream and re-derive every group element
and scalar from scratch (plain SHA-256 rejection sampling + modular
arithmetic), then compare against the submitted report.  A testing party can
re-implement the same checks in any language without the library.
"""

from __future__ import annotations

import hashlib
import unittest

import _bootstrap  # noqa: F401  (sys.path bootstrap under python -I)
from admission.group import DEFAULT_GROUP
from admission.report import SIDE_HIGH, SIDE_LOW, encode_bit_challenge
from admission.synthetic import SeedStream, make_synthetic_report

GROUP = DEFAULT_GROUP
P, Q, G, H = GROUP.p, GROUP.q, GROUP.g, GROUP.h
L, U, B = 100, 200, 8


def sha256_stream(seed: int):
    """Generator mirroring :class:`SeedStream` without importing it."""
    counter = 0
    size = (Q.bit_length() + 7) // 8
    mask = (1 << (size * 8)) - 1
    while True:
        block = hashlib.sha256(
            seed.to_bytes(32, "big") + counter.to_bytes(8, "big")
        ).digest()
        counter += 1
        candidate = int.from_bytes(block, "big") & mask
        if candidate < Q:
            yield candidate


def replay_witnesses(seed: int, lower: int, upper: int, b: int, usage: int) -> dict:
    """Replay the prover's random stream and return all private witnesses."""
    stream = sha256_stream(seed)
    r_global = next(stream)
    low_r = [next(stream) for _ in range(b)]
    high_r = [next(stream) for _ in range(b)]
    return {
        "r_global": r_global,
        "low_r": low_r,
        "high_r": high_r,
        "low_bits": [((usage - lower) >> i) & 1 for i in range(b)],
        "high_bits": [((upper - usage) >> i) & 1 for i in range(b)],
        # The remaining draws (announcement nonces, simulated challenges) are
        # consumed inside the OR proofs and are not needed for recomputation.
    }


class IndependentRecomputationTests(unittest.TestCase):
    def _assert_report_matches_witnesses(self, usage: int, seed: int) -> None:
        report = make_synthetic_report(
            tenant="indep", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=usage, seed=seed,
        )
        w = replay_witnesses(seed, L, U, B, usage)

        # 1. Global commitment C = g^usage h^r.
        self.assertEqual(
            report.commitment,
            pow(G, usage, P) * pow(H, w["r_global"], P) % P,
        )

        # 2. Every bit commitment B_{side,i} = g^bit h^r_i.
        for side_name, bits, rs in (
            (SIDE_LOW, w["low_bits"], w["low_r"]),
            (SIDE_HIGH, w["high_bits"], w["high_r"]),
        ):
            side = report.low if side_name == SIDE_LOW else report.high
            for i, bp in enumerate(side.bits):
                self.assertEqual(
                    bp.B,
                    pow(G, bits[i], P) * pow(H, rs[i], P) % P,
                    msg=f"{side_name}[{i}]",
                )

        # 3. Weighted blind-factor differences with the side-specific sign.
        weighted_low = sum((1 << i) * w["low_r"][i] for i in range(B)) % Q
        weighted_high = sum((1 << i) * w["high_r"][i] for i in range(B)) % Q
        self.assertEqual(report.low.r_delta,
                         (weighted_low - w["r_global"]) % Q)
        self.assertEqual(report.high.r_delta,
                         (weighted_high + w["r_global"]) % Q)

        # 4. Recombination targets from pure group arithmetic.
        low_product = 1
        high_product = 1
        for i in range(B):
            low_product = low_product * pow(report.low.bits[i].B, 1 << i, P) % P
            high_product = high_product * pow(report.high.bits[i].B, 1 << i, P) % P
        self.assertEqual(
            low_product * pow(H, -report.low.r_delta, P) % P,
            report.commitment * pow(G, -L, P) % P,
        )
        self.assertEqual(
            high_product * pow(H, -report.high.r_delta, P) % P,
            pow(G, U, P) * pow(report.commitment, -1, P) % P,
        )

        # 5. Every per-bit challenge equals the hash of the canonical transcript.
        for side_name in (SIDE_LOW, SIDE_HIGH):
            side = report.low if side_name == SIDE_LOW else report.high
            for i, bp in enumerate(side.bits):
                transcript = encode_bit_challenge(report, GROUP, side_name, i, bp)
                challenge = GROUP.hash_challenge(transcript)
                self.assertEqual((bp.e0 + bp.e1) % Q, challenge)
                for j, (a, e, z) in ((0, (bp.A0, bp.e0, bp.z0)),
                                     (1, (bp.A1, bp.e1, bp.z1))):
                    rhs = a * pow(bp.B * pow(G, -j, P) % P, e, P) % P
                    self.assertEqual(pow(H, z, P), rhs)

        # 6. Integer semantics: binary decompositions sum back exactly.
        self.assertEqual(sum(bit << i for i, bit in enumerate(w["low_bits"])),
                         usage - L)
        self.assertEqual(sum(bit << i for i, bit in enumerate(w["high_bits"])),
                         U - usage)

    def test_usage_exactly_at_lower_bound(self) -> None:
        self._assert_report_matches_witnesses(L, seed=7001)

    def test_usage_exactly_at_upper_bound(self) -> None:
        self._assert_report_matches_witnesses(U, seed=7002)

    def test_usage_at_both_ends_of_zero_width_interval(self) -> None:
        value = 33
        report = make_synthetic_report(
            tenant="indep", period="2026-11", unit="kwh",
            lower=value, upper=value, b=6, usage=value, seed=7003,
        )
        w = replay_witnesses(7003, value, value, 6, value)
        self.assertEqual(w["low_bits"], [0] * 6)
        self.assertEqual(w["high_bits"], [0] * 6)
        # Zero bits mean B = h^r with each side's own replayed blinders.
        for i, bp in enumerate(report.low.bits):
            self.assertEqual(bp.B, pow(H, w["low_r"][i], P))
        for i, bp in enumerate(report.high.bits):
            self.assertEqual(bp.B, pow(H, w["high_r"][i], P))

    def test_seedstream_agreement_with_independent_generator(self) -> None:
        lib_stream = SeedStream(424242)
        indep = sha256_stream(424242)
        for _ in range(20):
            self.assertEqual(lib_stream.randbelow(Q), next(indep))

    def test_repeated_tenants_across_periods_replay_to_distinct_reports(self) -> None:
        # Cross-period submissions share tenant and unit but differ in period;
        # their independently replayed commitments and receipts must differ.
        first = make_synthetic_report(
            tenant="series", period="2026-11", unit="kwh",
            lower=L, upper=U, b=B, usage=L, seed=8101,
        )
        second = make_synthetic_report(
            tenant="series", period="2026-12", unit="kwh",
            lower=L, upper=U, b=B, usage=U, seed=8102,
        )
        self.assertNotEqual(first.commitment, second.commitment)
        self.assertNotEqual(first, second)
        for report, usage, seed in ((first, L, 8101), (second, U, 8102)):
            w = replay_witnesses(seed, L, U, B, usage)
            self.assertEqual(
                report.commitment,
                pow(G, usage, P) * pow(H, w["r_global"], P) % P,
            )


if __name__ == "__main__":
    unittest.main()
