import sys
from itertools import combinations
sys.path.insert(0, ".")
import compressed_probe as cp


def brute(n, adj):
    colours = [-1] * n

    def kcol(k):
        colours[:] = [-1] * n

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


bad = 0
for n in range(1, 7):
    pairs = list(combinations(range(n), 2))
    for mask in range(1 << len(pairs)):
        adj = [set() for _ in range(n)]
        for i, (u, v) in enumerate(pairs):
            if mask >> i & 1:
                adj[u].add(v)
                adj[v].add(u)
        k, colours, clique = cp._exact_colouring(n, adj)
        if clique > k:
            print("BAD LOWER BOUND", n, mask, clique, k)
            raise SystemExit(1)
        if any(colours[u] == colours[v] for u, v in [(u, v) for u in range(n) for v in adj[u]]):
            print("IMPROPER", n, mask, colours)
            raise SystemExit(1)
        b = brute(n, adj)
        if k != b:
            bad += 1
            if bad <= 3:
                print("MISMATCH n=", n, "mask=", mask, "exact=", k, "brute=", b, [sorted(a) for a in adj])
    print("n", n, "done, mismatches so far", bad)
print("total mismatches", bad)
