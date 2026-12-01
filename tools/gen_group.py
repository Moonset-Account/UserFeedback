"""Generate deterministic safe-prime group parameters for the admission library.

This is a one-shot helper: run it once and hardcode the result into
admission/group.py.  It uses only the Python standard library and performs a
deterministic Miller-Rabin test with the first small prime bases.
"""
from __future__ import annotations

import hashlib
import secrets
import sys

# Small primes used both for trial division and as deterministic MR bases.
_SMALL_PRIMES = [
    2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67,
    71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139, 149,
    151, 157, 163, 167, 173, 179, 181, 191, 193, 197, 199, 211, 223, 227, 229,
    233, 239, 241, 251,
]


def _miller_rabin(n: int) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d = n - 1
    s = 0
    while d % 2 == 0:
        s += 1
        d //= 2
    for a in _SMALL_PRIMES:
        if a >= n:
            continue
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def main(bits: int) -> None:
    """Search for q (bits-bit prime) with p = 2q + 1 also prime."""
    attempts = 0
    while True:
        attempts += 1
        q = secrets.randbits(bits)
        q |= (1 << (bits - 1)) | 1
        p = 2 * q + 1
        if any(p % sp == 0 for sp in _SMALL_PRIMES):
            continue
        if not _miller_rabin(q):
            continue
        if not _miller_rabin(p):
            continue
        break

    g = pow(4, 2, p)  # 4^2 = 16; quadratic residue, generator of QR subgroup
    assert pow(g, q, p) == 1 and g != 1
    h = pow(g, int.from_bytes(hashlib.sha256(b"admission/independent-generator/v1").digest(), "big"), p)
    assert h != 1 and h != g

    print(f"# attempts: {attempts}", file=sys.stderr)
    print(f"P_BITS = {p.bit_length()}")
    print(f"Q_BITS = {q.bit_length()}")
    print(f"P = {p}")
    print(f"Q = {q}")
    print(f"G = {g}")
    print(f"H = {h}")
    h2 = hashlib.sha256()
    h2.update(b"admission/group/v1")
    h2.update(p.to_bytes((p.bit_length() + 7) // 8, "big"))
    h2.update(q.to_bytes((q.bit_length() + 7) // 8, "big"))
    print(f"GROUP_ID = {h2.hexdigest()}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 256)
