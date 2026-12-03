"""Small prime field arithmetic used by the replicated secret sharing calculator.

The whole protocol is defined over a single prime modulus ``p`` (the task's
"给定的小素数域").  All wire values, product terms and masking randomness live
in :math:`\\mathbb{F}_p`.
"""

from __future__ import annotations

from typing import Any


def is_prime(p: int) -> bool:
    """Trial-division primality test, adequate for the small moduli used here."""
    if not isinstance(p, int) or isinstance(p, bool):
        return False
    if p < 2:
        return False
    if p == 2:
        return True
    if p % 2 == 0:
        return False
    d = 3
    while d * d <= p:
        if p % d == 0:
            return False
        d += 2
    return True


class PrimeField:
    """Immutable wrapper around arithmetic modulo a prime ``p``."""

    __slots__ = ("p",)

    def __init__(self, p: int) -> None:
        if not is_prime(p):
            raise ValueError(f"modulus must be a prime >= 2, got {p!r}")
        self.p = p

    # -- basic operations -------------------------------------------------
    def reduce(self, x: int) -> int:
        """Reduce an arbitrary integer into ``[0, p)``."""
        return int(x) % self.p

    def add(self, a: int, b: int) -> int:
        return (a + b) % self.p

    def sub(self, a: int, b: int) -> int:
        return (a - b) % self.p

    def mul(self, a: int, b: int) -> int:
        return (a * b) % self.p

    def neg(self, a: int) -> int:
        return (-a) % self.p

    def rand(self, rng: Any) -> int:
        """Draw one uniform field element from an ``rng`` with ``randrange``."""
        return rng.randrange(self.p)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PrimeField) and other.p == self.p

    def __hash__(self) -> int:
        return hash(("PrimeField", self.p))

    def __repr__(self) -> str:
        return f"PrimeField(p={self.p})"
