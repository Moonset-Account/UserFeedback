"""Developer scratch check: verifies the bitmask chromatic recurrence used by
the exact solver in ``compressed_probe.py`` against exhaustive brute force.

Run: ``python3 dev/check_recurrence.py`` (not part of the unit suite).
"""

from functools import lru_cache
from itertools import combinations


def exact_dp(n, edges):
    adj = [0] * n
    for u, v in edges:
        adj[u] |= 1 << v
        adj[v] |= 1 << u
    size = 1 << n
    mis = [0] * size
    for S in range(1, size):
        lsb = S & -S
        v = lsb.bit_length() - 1
        rest = S ^ lsb
        mis[S] = max(mis[rest], 1 + mis[rest & ~adj[v]])

    @lru_cache(maxsize=None)
    def mis_with(v, S):
        chosen = 1 << v
        rest = S & ~adj[v] & ~chosen
        while rest:
            lsb = rest & -rest
            u = lsb.bit_length() - 1
            cand = rest & ~adj[u] & ~lsb
            if mis[rest] == 1 + mis[cand]:
                chosen |= lsb
                rest = cand
            else:
                rest ^= lsb
        return chosen

    @lru_cache(maxsize=None)
    def f(S):
        if S == 0:
            return 0
        best = n + 1
        rem = S
        while rem:
            lsb = rem & -rem
            v = lsb.bit_length() - 1
            X = mis_with(v, S)
            cand = 1 + f(S & ~X)
            if cand < best:
                best = cand
            rem ^= lsb
        return best

    return f(size - 1)


def brute(n, edges):
    adj = [set() for _ in range(n)]
    for u, v in edges:
        adj[u].add(v)
        adj[v].add(u)

    def kcol(k):
        colours = [-1] * n

        def bt(i):
            if i == n:
                return True
            for c in range(k):
                if all(colours[u] != c for u in adj[i]):
                    colours[i] = c
                    if bt(i + 1):
                        return True
                    colours[i] = -1
            return False

        return bt(0)

    for k in range(1, n + 1):
        if kcol(k):
            return k
    return n


if __name__ == "__main__":
    for n in range(0, 7):
        pairs = list(combinations(range(n), 2))
        for mask in range(1 << len(pairs)):
            edges = [pairs[i] for i in range(len(pairs)) if mask >> i & 1]
            a = exact_dp(n, edges)
            b = brute(n, edges)
            if a != b:
                print("MISMATCH", n, edges, a, b)
                raise SystemExit(1)
        print("n", n, "all", 1 << len(pairs), "graphs ok")
    print("recurrence verified")
