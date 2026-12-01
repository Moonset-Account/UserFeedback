"""Accumulator arithmetic and the receipt / witness renewal checks.

Model (synthetic, small integers)
---------------------------------
Let ``n`` be a small integer modulus and ``g`` a base invertible modulo ``n``
(``gcd(g, n) == 1``).  A directory version with distinct prime representatives
``R = (r_1, ..., r_k)`` has accumulator

    A = g ** (r_1 * ... * r_k) mod n

and the witness of member ``i`` is the accumulator with the member's own
representative removed:

    W_i = g ** (product(R) / r_i) mod n.

Membership is checked by the single exponentiation ``W_i ** r_i == A mod n``.

For a change receipt with deleted product ``D`` and added product ``A`` and
post-deletion intermediate ``M`` the library verifies, in order:

1. ``M ** D == old_acc``                         (deletion product restores old)
2. ``M ** A == final_acc``                       (addition product reaches final)
3. if ``D == 1`` (nothing deleted) then ``M == old_acc`` literally.

Witness renewal for a surviving member
--------------------------------------
Given the legacy witness ``W = g ** (P / r)`` where ``P`` is the old full
product and ``r`` is the member's own prime (not deleted), the receipt gives
``M = g ** (P / D)`` and the new product is ``P' = P * A / D``.  We need
``W' = g ** (P' / r)``.  Choose Bezout coefficients ``alpha, beta`` with

    alpha * D + beta * r = A,   0 <= alpha < r,

which is possible because ``gcd(D, r) == 1`` for a surviving member.  Then

    W' = W ** alpha * M ** beta mod n

has exponent ``alpha * P/r + beta * P/D = (P / (D*r)) * (alpha*D + beta*r)
= P*A/(D*r) = P'/r``.  ``beta`` may be negative; negative powers are evaluated
through the modular inverse (the base and every accumulator residue are units
because ``g`` is invertible).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from math import gcd

from .errors import ReceiptEquationError

DEFAULT_MODULUS = 1_000_001  # synthetic composite: 101 * 9901, small integer
DEFAULT_BASE = 7             # gcd(7, 1_000_001) == 1 -> invertible base


def product(values: Iterable[int]) -> int:
    """Exact integer product of ``values`` (empty product is ``1``)."""
    result = 1
    for value in values:
        result *= int(value)
    return result


def is_prime(value: int) -> bool:
    """Trial-division primality test, adequate for the small synthetic reps."""
    n = int(value)
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    divisor = 3
    while divisor * divisor <= n:
        if n % divisor == 0:
            return False
        divisor += 2
    return True


def mod_inverse(a: int, modulus: int) -> int:
    """Inverse of ``a`` modulo ``modulus`` via the extended Euclidean algorithm.

    Raises ``ValueError`` when ``gcd(a, modulus) != 1``.
    """
    if modulus <= 1:
        raise ValueError(f"modulus must be > 1, got {modulus!r}")
    old_r, r = int(a) % modulus, modulus
    old_x, x = 1, 0
    while r:
        quotient = old_r // r
        old_r, r = r, old_r - quotient * r
        old_x, x = x, old_x - quotient * x
    if old_r != 1:
        raise ValueError(f"no modular inverse for {a!r} modulo {modulus!r}")
    return old_x % modulus


def pow_mod_signed(base: int, exponent: int, modulus: int) -> int:
    """``pow(base, exponent, modulus)`` with support for negative exponents.

    A negative exponent requires ``base`` to be invertible modulo ``modulus``.
    """
    exponent = int(exponent)
    if exponent >= 0:
        return pow(int(base), exponent, modulus)
    inverse = mod_inverse(int(base) % modulus, modulus)
    return pow(inverse, -exponent, modulus)


def accumulator_value(base: int, representatives: Iterable[int], modulus: int) -> int:
    """Compute ``base ** (product of representatives) mod modulus``."""
    return pow(int(base), product(representatives), modulus)


def witness_value(
    base: int,
    representatives: Iterable[int],
    self_representative: int,
    modulus: int,
) -> int:
    """Compute the witness removing ``self_representative`` from the product."""
    reps = tuple(int(r) for r in representatives)
    total = product(reps)
    self_representative = int(self_representative)
    if total % self_representative != 0:
        raise ValueError(
            f"representative {self_representative} is not a factor of the "
            f"representative product {total}"
        )
    return pow(int(base), total // self_representative, modulus)


def check_member_witness(
    witness: int,
    self_representative: int,
    accumulator: int,
    modulus: int,
) -> bool:
    """Return True iff ``witness ** self_rep == accumulator (mod modulus)``."""
    return pow(int(witness), int(self_representative), modulus) == int(accumulator)


def _check_residue(name: str, value: int, modulus: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ReceiptEquationError(f"{name} must be an integer residue, got {type(value)!r}")
    if not 0 <= value < modulus:
        raise ReceiptEquationError(
            f"{name}={value} is not a canonical residue in [0, {modulus})"
        )


def verify_receipt_equations(
    old_accumulator: int,
    intermediate: int,
    final_accumulator: int,
    deleted: Sequence[int],
    added: Sequence[int],
    modulus: int,
) -> None:
    """Verify the two mandated receipt equations.

    Raises :class:`ReceiptEquationError` with a diagnostic message on failure.
    The checks are performed in the mandated order: deletion first, addition
    second.  An empty deletion set additionally requires the intermediate
    value to be *equal* (not merely related by a first-power equation) to the
    previous accumulator.
    """
    _check_residue("old_accumulator", old_accumulator, modulus)
    _check_residue("intermediate", intermediate, modulus)
    _check_residue("final_accumulator", final_accumulator, modulus)

    deleted_product = product(deleted)
    added_product = product(added)

    if len(tuple(deleted)) == 0 and intermediate != old_accumulator:
        raise ReceiptEquationError(
            "receipt has an empty deletion set but the post-deletion "
            f"intermediate {intermediate} != previous accumulator {old_accumulator}"
        )

    deletion_power = pow(intermediate, deleted_product, modulus)
    if deletion_power != old_accumulator:
        raise ReceiptEquationError(
            "deletion check failed: intermediate^"
            f"{deleted_product} = {deletion_power} mod {modulus} != old "
            f"accumulator {old_accumulator}"
        )

    addition_power = pow(intermediate, added_product, modulus)
    if addition_power != final_accumulator:
        raise ReceiptEquationError(
            "addition check failed: intermediate^"
            f"{added_product} = {addition_power} mod {modulus} != final "
            f"accumulator {final_accumulator}"
        )


def renew_member_witness(
    *,
    old_witness: int,
    self_representative: int,
    deleted: Sequence[int],
    added: Sequence[int],
    intermediate: int,
    final_accumulator: int,
    modulus: int,
) -> int:
    """Derive the new witness for a member that survives a receipt.

    The member's own representative must not be among ``deleted``.  The result
    is checked against ``final_accumulator`` and a
    :class:`ReceiptEquationError` is raised if the post-condition fails.
    """
    self_rep = int(self_representative)
    deleted_tuple = tuple(int(r) for r in deleted)
    added_tuple = tuple(int(r) for r in added)

    if self_rep in deleted_tuple:
        raise ReceiptEquationError(
            "cannot renew a witness whose own representative was deleted; "
            "the credential must be revoked and re-registered"
        )

    deleted_product = product(deleted_tuple)
    added_product = product(added_tuple)

    if gcd(deleted_product, self_rep) != 1:
        raise ReceiptEquationError(
            f"self representative {self_rep} is not coprime to deletion "
            f"product {deleted_product}"
        )

    # alpha * D + beta * r = A with 0 <= alpha < r.
    d_inverse_mod_r = mod_inverse(deleted_product % self_rep, self_rep)
    alpha = (added_product * d_inverse_mod_r) % self_rep
    beta = (added_product - alpha * deleted_product) // self_rep
    if alpha * deleted_product + beta * self_rep != added_product:  # defensive
        raise ReceiptEquationError("Bezout coefficient construction failed")

    new_witness = pow(int(old_witness), alpha, modulus)
    new_witness = new_witness * pow_mod_signed(intermediate, beta, modulus) % modulus

    if not check_member_witness(new_witness, self_rep, final_accumulator, modulus):
        raise ReceiptEquationError(
            "renewed witness does not verify against the receipt final accumulator"
        )
    return new_witness
