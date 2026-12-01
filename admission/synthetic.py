"""Deterministic synthetic material for independently reproducible tests.

A :class:`SeedStream` is a pure-Python, allocation-free ``randbelow``
implementation: each draw is ``SHA256(seed || counter)`` with rejection
sampling against the modulus, exactly as a testing party re-implementing the
library would do.  Given the same integer seed, every blinding factor and
protocol nonce is reproduced bit-for-bit, so proofs and receipts can be
recomputed independently.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from admission.group import DEFAULT_GROUP, Group
from admission.prover import prove_usage
from admission.report import AdmissionReport


@dataclass
class SeedStream:
    """Deterministic stream of uniform scalars in ``Z_q``."""

    seed: int
    _counter: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.seed, int) or self.seed < 0:
            raise ValueError("seed must be a non-negative integer")

    def randbelow(self, n: int) -> int:
        """Return the next deterministic value in [0, n)."""
        if n <= 0:
            raise ValueError("randbelow requires a positive modulus")
        size = (n.bit_length() + 7) // 8
        mask = (1 << (size * 8)) - 1
        while True:
            block = hashlib.sha256(
                self.seed.to_bytes(32, "big") + self._counter.to_bytes(8, "big")
            ).digest()
            self._counter += 1
            candidate = int.from_bytes(block, "big") & mask
            if candidate < n:
                return candidate


def make_synthetic_report(
    *,
    tenant: str,
    period: str,
    unit: str,
    lower: int,
    upper: int,
    b: int,
    usage: int,
    seed: int,
    group: Group = DEFAULT_GROUP,
) -> AdmissionReport:
    """Produce a fully reproducible admission report from synthetic inputs."""
    stream = SeedStream(seed)
    # The first draw is the global commitment blinding factor; all later draws
    # are bit blinders, announcement nonces and simulated challenges.  Fixing
    # it explicitly keeps the commitment C itself reproducible.
    r_commitment = stream.randbelow(group.q)
    return prove_usage(
        tenant=tenant,
        period=period,
        unit=unit,
        lower=lower,
        upper=upper,
        b=b,
        usage=usage,
        r_commitment=r_commitment,
        rng=stream.randbelow,
        group=group,
    )
