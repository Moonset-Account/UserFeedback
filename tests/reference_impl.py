"""Independent from-scratch reference of the documented algorithm.

This module is intentionally written as a plain, line-by-line restatement of
the specification using only hmac/hashlib.  The test suite cross-checks the
library against it so a shared mistake in ``pseudonym_perm`` cannot hide a
spec deviation.
"""

from __future__ import annotations

import hashlib
import hmac


def ref_mask(key: bytes, round_index: int, right: int, half: int, block_len: int) -> int:
    message = round_index.to_bytes(4, "big") + right.to_bytes(block_len, "big")
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return int.from_bytes(digest[:block_len], "big") & ((1 << half) - 1)


def ref_feistel_forward(word: int, width: int, key: bytes, rounds: int = 4) -> int:
    half = width // 2
    half_mask = (1 << half) - 1
    block_len = (half + 7) // 8
    left = word >> half
    right = word & half_mask
    for i in range(rounds):
        mask = ref_mask(key, i, right, half, block_len)
        left, right = right, left ^ mask
    return (left << half) | right


def ref_feistel_inverse(word: int, width: int, key: bytes, rounds: int = 4) -> int:
    half = width // 2
    half_mask = (1 << half) - 1
    block_len = (half + 7) // 8
    left = word >> half
    right = word & half_mask
    for i in range(rounds - 1, -1, -1):
        mask = ref_mask(key, i, left, half, block_len)
        left, right = right ^ mask, left
    return (left << half) | right


def ref_forward_walk(rank: int, m: int, width: int, key: bytes):
    path = []
    word = ref_feistel_forward(rank, width, key)
    path.append(word)
    while word >= m:
        word = ref_feistel_forward(word, width, key)
        path.append(word)
    return word, tuple(path)


def ref_reverse_walk(pseudonym_rank: int, m: int, width: int, key: bytes):
    path = []
    word = ref_feistel_inverse(pseudonym_rank, width, key)
    path.append(word)
    while word >= m:
        word = ref_feistel_inverse(word, width, key)
        path.append(word)
    return word, tuple(path)
