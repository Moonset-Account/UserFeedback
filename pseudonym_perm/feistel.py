"""Four-round equal-half Feistel permutation with HMAC-SHA256 round masks and
domain-preserving cycle walking.

Canonical encoding (all byte order is big-endian / network order)
-----------------------------------------------------------------
For a version with Feistel width ``W = 2h``:

* A W-bit word ``x`` is split as ``L = x >> h`` (high h bits) and
  ``R = x & (2**h - 1)`` (low h bits).
* The fixed-length right-half block is ``R.to_bytes(B, "big")`` where
  ``B = ceil(h / 8)``.  ``R < 2**h <= 2**(8B)`` so the encoding is injective.
* The round label is the round index as a fixed 4-byte big-endian uint32
  (rounds 0..3).
* The mask for round ``i`` and right half ``R`` is::

      digest = HMAC_SHA256(key, u32be(i) || R.to_bytes(B, "big"))
      mask   = int.from_bytes(digest[:B], "big") & (2**h - 1)

  Taking the first ``B`` digest bytes and masking the low ``h`` bits keeps the
  result a valid h-bit half.  The HMAC key is the per-version secret, so the
  mask family is version-scoped even though the message only contains the
  round number and the right-half block (as the task specifies).

Feistel equations (4 rounds)
---------------------------
Forward, for i = 0..3::

    L_{i+1} = R_i
    R_{i+1} = L_i XOR M_i(R_i)

Inverse, for i = 3..0, given pair ``(L_{i+1}, R_{i+1})``::

    R_i = L_{i+1}
    L_i = R_{i+1} XOR M_i(L_{i+1})

Cycle walking
-------------
The Feistel network is a permutation of the whole ``2**W``-element space, but
ranks only occupy ``D = [0, M)``.  Forward walking applies the Feistel
permutation at least once and keeps applying it while the result is outside
``D``::

    y = F(rank)
    while y >= M:
        y = F(y)

Because every Feistel orbit is a finite cycle containing the starting rank
(which is in ``D``), the walk always terminates.  It maps each domain element
to the *next* domain element on its Feistel cycle, hence is a bijection of
``D``.  The corresponding reverse walk applies ``F^{-1}`` once
unconditionally and continues while the current word is outside ``D``::

    x = F^{-1}(pseudonym_rank)
    while x >= M:
        x = F^{-1}(x)

This recovers the predecessor domain element and is the exact inverse of the
forward walk (verified exhaustively in tests for small widths and by
full-domain round trips for synthetic domains up to several thousand ranks).
"""

from __future__ import annotations

import hmac
import hashlib
from dataclasses import dataclass

from .domain import LicenseDomain

ROUNDS = 4
ROUND_LABEL_BYTES = 4
HASH_NAME = "sha256"


def round_message(round_index: int, right_half: int, block_len: int) -> bytes:
    """Build the canonical HMAC message ``u32be(round) || right_block``."""
    if not 0 <= round_index < ROUNDS:
        raise ValueError(f"轮号必须在 0..{ROUNDS - 1} 之间，收到 {round_index}")
    if right_half < 0:
        raise ValueError("右半块不能为负数")
    return (
        round_index.to_bytes(ROUND_LABEL_BYTES, "big")
        + right_half.to_bytes(block_len, "big")
    )


def round_mask(
    key: bytes,
    round_index: int,
    right_half: int,
    domain: LicenseDomain,
) -> int:
    """Return the h-bit HMAC-SHA256 mask for one Feistel round."""
    message = round_message(round_index, right_half, domain.block_len)
    digest = hmac.new(key, message, getattr(hashlib, HASH_NAME)).digest()
    raw = int.from_bytes(digest[: domain.block_len], "big")
    return raw & domain.half_mask


def feistel_forward(
    word: int,
    domain: LicenseDomain,
    key: bytes,
    *,
    rounds: int = ROUNDS,
) -> int:
    """Apply the ``rounds``-round equal-half Feistel permutation to a W-bit word."""
    h = domain.half
    half_mask = domain.half_mask
    left = word >> h
    right = word & half_mask
    for i in range(rounds):
        mask = round_mask(key, i, right, domain)
        left, right = right, left ^ mask
    return (left << h) | right


def feistel_inverse(
    word: int,
    domain: LicenseDomain,
    key: bytes,
    *,
    rounds: int = ROUNDS,
) -> int:
    """Invert :func:`feistel_forward` (same key, same round order reversed)."""
    h = domain.half
    half_mask = domain.half_mask
    left = word >> h
    right = word & half_mask
    for i in range(rounds - 1, -1, -1):
        # At this inverse step the round's right half R_i equals current L.
        mask = round_mask(key, i, left, domain)
        left, right = right ^ mask, left
    return (left << h) | right


@dataclass(frozen=True)
class WalkResult:
    """Outcome of a cycle walk.

    ``path`` contains every Feistel application output in order: for a forward
    walk ``path[0] = F(rank)`` and ``path[-1]`` is the first result in
    ``[0, M)``; all earlier entries are ``>= M``.  For a reverse walk
    ``path[0] = F^{-1}(p)`` and ``path[-1]`` is the recovered rank.
    """

    final: int
    path: tuple[int, ...]

    @property
    def applications(self) -> int:
        return len(self.path)


def forward_walk(rank: int, domain: LicenseDomain, key: bytes) -> WalkResult:
    """Cycle-walk a rank forward until it lands back in the rank domain."""
    if not 0 <= rank < domain.m:
        raise ValueError(f"正向游走起点秩 {rank} 不在 [0, {domain.m - 1}]")
    path: list[int] = []
    word = feistel_forward(rank, domain, key)
    path.append(word)
    while word >= domain.m:
        word = feistel_forward(word, domain, key)
        path.append(word)
    return WalkResult(final=word, path=tuple(path))


def reverse_walk(pseudonym_rank: int, domain: LicenseDomain, key: bytes) -> WalkResult:
    """Reverse cycle walk: inverse Feistel until the original rank is reached."""
    if not 0 <= pseudonym_rank < domain.m:
        raise ValueError(f"反向游走起点假名秩 {pseudonym_rank} 不在 [0, {domain.m - 1}]")
    path: list[int] = []
    word = feistel_inverse(pseudonym_rank, domain, key)
    path.append(word)
    while word >= domain.m:
        word = feistel_inverse(word, domain, key)
        path.append(word)
    return WalkResult(final=word, path=tuple(path))
