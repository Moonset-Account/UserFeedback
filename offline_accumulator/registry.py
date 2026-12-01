"""Registration-authority representative assignment.

The authority assigns mutually distinct prime representatives.  A prime that
has ever been assigned (including to a revoked member) is never reused; when a
member re-registers after revocation they receive a fresh prime.
"""

from __future__ import annotations

from collections.abc import Iterator

from .errors import RegistryError
from .mathcore import is_prime


def prime_generator() -> Iterator[int]:
    """Infinite stream of prime numbers (trial division, deterministic)."""
    candidate = 2
    while True:
        if is_prime(candidate):
            yield candidate
        candidate += 1


class PrimeRegistry:
    """Tracks member-id -> current prime assignment and all used primes."""

    def __init__(self) -> None:
        self._primes = prime_generator()
        self._used: set[int] = set()
        self._active: dict[str, int] = {}
        #: member id -> every representative ever assigned to that member
        self.history: dict[str, list[int]] = {}

    def allocate(self, member_id: str | None = None, prime: int | None = None) -> int:
        """Allocate a fresh distinct prime, optionally pinning its value.

        If ``prime`` is given it must be prime and must never have been used.
        When ``member_id`` is given the allocation becomes that member's active
        representative (previous ones stay in history and stay consumed).
        """
        if prime is not None:
            prime = int(prime)
            if not is_prime(prime):
                raise RegistryError(f"requested representative {prime} is not prime")
            if prime in self._used:
                raise RegistryError(
                    f"representative {prime} has already been assigned; "
                    "re-registration must use a new representative"
                )
        else:
            prime = next(p for p in self._primes if p not in self._used)

        self._used.add(prime)
        if member_id is not None:
            self._active[member_id] = prime
            self.history.setdefault(member_id, []).append(prime)
        return prime

    def assign(self, member_id: str, prime: int | None = None) -> int:
        """Register (or re-register) ``member_id`` with a distinct prime."""
        return self.allocate(member_id, prime)

    def reregister(self, member_id: str, prime: int | None = None) -> int:
        """Explicit re-registration: the member gets a brand-new representative."""
        return self.allocate(member_id, prime)

    def representative(self, member_id: str) -> int:
        """Current active representative for ``member_id``."""
        try:
            return self._active[member_id]
        except KeyError as exc:
            raise RegistryError(f"no active representative for member {member_id!r}") from exc

    def active_members(self) -> dict[str, int]:
        """Return a copy of the current member-id -> representative mapping."""
        return dict(self._active)

    def used_primes(self) -> frozenset[int]:
        """All representatives ever allocated (globally distinct)."""
        return frozenset(self._used)

    def is_fresh(self, prime: int) -> bool:
        return int(prime) not in self._used
