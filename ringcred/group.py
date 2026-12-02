"""Prime-order group arithmetic and deterministic small-group fixtures.

This module provides arithmetic policy only.  It makes no security claim:
the fixture groups are deliberately small so that tests are fast and fully
reproducible.  They are not suitable for deployment (see README).
"""

from __future__ import annotations


class GroupError(ValueError):
    """Raised when a group description or an element is invalid."""


def is_probable_prime(n: int) -> bool:
    """Deterministic Miller-Rabin test, exact for all values below 3.3e24.

    The fixed witness set below is a proven deterministic base set for that
    range, which comfortably covers every prime used by this module.
    """
    if not isinstance(n, int):
        return False
    if n < 2:
        return False
    small_primes = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
    for p in small_primes:
        if n % p == 0:
            return n == p
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for a in small_primes:
        if a % n == 0:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def int_to_bytes(value: int, size: int) -> bytes:
    """Left-pad ``value`` to exactly ``size`` bytes; reject overflow."""
    if not isinstance(value, int) or value < 0:
        raise ValueError("cannot encode a non-negative integer")
    if value.bit_length() > 8 * size:
        raise ValueError("integer does not fit in %d bytes" % size)
    return value.to_bytes(size, "big")


def length_prefixed(value: bytes) -> bytes:
    """4-byte big-endian length prefix followed by ``value``.

    Used for every variable-length hash input so that concatenations cannot
    be reinterpreted (e.g. ``b"ab" + b"c"`` vs ``b"a" + b"bc"``).
    """
    if not isinstance(value, bytes):
        raise TypeError("length-prefixed value must be bytes")
    if len(value) >= 1 << 32:
        raise ValueError("value is too long to length-prefix")
    return len(value).to_bytes(4, "big") + value


class PrimeOrderGroup:
    """A prime-order subgroup given by explicit, publicly checkable parameters.

    ``p`` is prime, ``q`` is an odd prime divisor of ``p - 1`` and the
    subgroup order, ``g`` generates that subgroup, and ``element_size`` is the
    fixed byte length used for every element and scalar encoding.

    Construction validates all of the above and raises :class:`GroupError`
    otherwise.
    """

    def __init__(self, p: int, q: int, g: int, element_size: int) -> None:
        if not all(isinstance(x, int) for x in (p, q, g, element_size)):
            raise GroupError("group parameters must be integers")
        if not is_probable_prime(p):
            raise GroupError("p is not prime")
        if not is_probable_prime(q):
            raise GroupError("q is not an odd prime")
        if q == 2:
            raise GroupError("q must be an odd prime")
        if (p - 1) % q != 0:
            raise GroupError("q does not divide p - 1")
        if not (1 < g < p):
            raise GroupError("generator out of range")
        if pow(g, q, p) != 1:
            raise GroupError("generator is not in the order-q subgroup")
        if g == 1:
            raise GroupError("generator must not be the identity")
        # g != 1 and g^q == 1 with q prime imply ord(g) == q.
        if element_size <= 0:
            raise GroupError("element_size must be positive")
        if p.bit_length() > 8 * element_size:
            raise GroupError("element_size is too small for p")
        self.p = p
        self.q = q
        self.g = g
        self.element_size = element_size

    # -- encoding ---------------------------------------------------------
    def encode(self, value: int) -> bytes:
        """Encode any subgroup element, identity included."""
        if not self.is_group_element(value):
            raise GroupError("value is not a group element")
        return int_to_bytes(value, self.element_size)

    def encode_member(self, value: int) -> bytes:
        """Encode a member key / credential image: identity is rejected."""
        if not self.is_member(value):
            raise GroupError("value is not a valid non-identity member element")
        return int_to_bytes(value, self.element_size)

    def encode_scalar(self, value: int) -> bytes:
        if not self.is_scalar(value):
            raise GroupError("value is not a scalar")
        return int_to_bytes(value, self.element_size)

    def encode_digest_parts(self, *parts: bytes) -> bytes:
        """Length-prefixed concatenation, matching :func:`length_prefixed`."""
        return b"".join(length_prefixed(part) for part in parts)

    # -- membership -------------------------------------------------------
    def is_member(self, value: object) -> bool:
        """True iff ``value`` is a *non-identity* element of the order-q subgroup.

        Use this for public keys, credential images and sampled elements: the
        identity is never a legitimate value for any of those.
        """
        return self.is_group_element(value) and value != 1

    def is_group_element(self, value: object) -> bool:
        """True iff ``value`` lies in the order-q subgroup, identity included.

        Intermediate ring terms such as ``g^s * P^c`` legitimately equal the
        identity (e.g. ``c == 0`` and ``s == 0``), so group arithmetic uses
        this weaker predicate.
        """
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        if not (0 < value < self.p):
            return False
        return pow(value, self.q, self.p) == 1

    def is_scalar(self, value: object) -> bool:
        if isinstance(value, bool):
            return False
        return isinstance(value, int) and 0 <= value < self.q

    # -- group operations -------------------------------------------------
    def mul(self, a: int, b: int) -> int:
        if not self.is_group_element(a) or not self.is_group_element(b):
            raise GroupError("operand is not a group element")
        return (a * b) % self.p

    def inv(self, a: int) -> int:
        if not self.is_group_element(a):
            raise GroupError("operand is not a group element")
        return pow(a, self.q - 1, self.p)

    def div(self, a: int, b: int) -> int:
        return self.mul(a, self.inv(b))

    def exp(self, base: int, exponent: int) -> int:
        if not self.is_group_element(base):
            raise GroupError("base is not a group element")
        if not self.is_scalar(exponent):
            raise GroupError("exponent is not a scalar")
        return pow(base, exponent, self.p)

    # -- scalar arithmetic ------------------------------------------------
    def scalar_add(self, a: int, b: int) -> int:
        return (a + b) % self.q

    def scalar_mul(self, a: int, b: int) -> int:
        return (a * b) % self.q

    def scalar_neg(self, a: int) -> int:
        return (self.q - a) % self.q

    def scalar_inv(self, a: int) -> int:
        if not self.is_scalar(a) or a == 0:
            raise GroupError("cannot invert a zero scalar")
        return pow(a, -1, self.q)


# -- deterministic fixtures ----------------------------------------------

FIXTURE_MAIN = dict(p=23747, q=383, g=11364, element_size=4)
FIXTURE_ALT = dict(p=4967, q=191, g=4694, element_size=4)
FIXTURE_ALT2 = dict(p=10211, q=1021, g=1024, element_size=4)


def build_small_group() -> PrimeOrderGroup:
    """The primary reproducible small group (element size 4 bytes).

    ``p = 23747``, ``q = 383``, ``g = 11364``, subgroup order exactly ``q``.
    """
    return PrimeOrderGroup(**FIXTURE_MAIN)


def build_alternate_group() -> PrimeOrderGroup:
    """A second, independent valid group (``p = 4967``, ``q = 191``)."""
    return PrimeOrderGroup(**FIXTURE_ALT)


def build_alternate_group_2() -> PrimeOrderGroup:
    """A third, independent valid group (``p = 10211``, ``q = 1021``)."""
    return PrimeOrderGroup(**FIXTURE_ALT2)


def build_valid_group_set():
    """Every valid fixture group; used to check cross-group rejection."""
    return [build_small_group(), build_alternate_group(), build_alternate_group_2()]
