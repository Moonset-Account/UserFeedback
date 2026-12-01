"""Deterministic, dependency-free mixing primitives.

The id XOR field works on the integer representation of message ids.  The
independent check value is a separate 64-bit mixing of the id with a domain
seed, so a match on ``id_xor`` alone is never accepted without the check.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MASK64 = (1 << 64) - 1

# Constants used for domain separation.
_CHECK_DOMAIN = 0x9E3779B97F4A7C15
_MAPPING_DOMAIN = 0xBF58476D1CE4E5B9


def splitmix64(x: int) -> int:
    """The SplitMix64 finalizer: a deterministic 64-bit permutation."""
    x = (int(x) + 0x9E3779B97F4A7C15) & MASK64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & MASK64
    return x ^ (x >> 31)


def default_check(id_value: int, seed: int = 0, mask: int = MASK64) -> int:
    """Independent per-id check value in ``[0, mask]``.

    Uses a different domain constant and seed from the cell-mapping hashes.
    """
    z = splitmix64((int(id_value) & MASK64) ^ (int(seed) & MASK64) ^ _CHECK_DOMAIN)
    return z & mask


def mapping_hash(id_value: int, bucket: int, stream: int, seed: int) -> int:
    """Deterministic hash stream used by :class:`HashThreeCellMapping`."""
    x = (int(id_value) & MASK64) ^ (int(seed) & MASK64)
    x ^= (int(bucket) & 0xFFFFFFFF) << 32
    x ^= (int(stream) & MASK64) * _MAPPING_DOMAIN
    return splitmix64(x)


def canonical_dumps(obj: Any) -> str:
    """Canonical JSON string used for stable configuration fingerprints."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
