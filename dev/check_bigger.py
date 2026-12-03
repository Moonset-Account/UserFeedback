"""Developer scratch check: exact colouring vs brute force on 7-9 vertex graphs.

Run: ``python3 -I dev/check_bigger.py`` (not part of the unit suite).
"""

import random
import sys

sys.path.insert(0, ".")
import compressed_probe as cp  # noqa: E402


def brute(n, adjacency):
    colours = [-1] * n

    def feasible(k):
        colours[:] = [-1] * n

        def bt(i):
            if i == n:
                return True
            for c in range(k):
                if all(colours[u] != c for u in adjacency[i]):
                    colours[i] = c
                    if bt(i + 1):
                        return True
                    colours[i] = -1
            return False

        return bt(0)

    for k in range(1, n + 1):
        if feasible(k):
            return k
    return n


def main():
    rng = random.Random(99)
    for n in (7, 8, 9):
        for trial in range(600):
            p = rng.random() * 0.6
            adjacency = [set() for _ in range(n)]
            for u in range(n):
                for v in range(u + 1, n):
                    if rng.random() < p:
                        adjacency[u].add(v)
                        adjacency[v].add(u)
            k, colours, clique = cp._exact_colouring(n, adjacency)
            expected = brute(n, adjacency)
            assert k == expected, (n, trial, k, expected, [sorted(a) for a in adjacency])
            assert clique <= k
            for u in range(n):
                for v in adjacency[u]:
                    assert colours[u] != colours[v]
        print(f"n={n}: 600 random graphs agree with brute force")


if __name__ == "__main__":
    main()
