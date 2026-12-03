"""Developer scratch check: timing of the exact solver on dense graphs.

Run: ``python3 -I dev/bench.py`` (not part of the unit suite).
"""

import random
import sys
import time

sys.path.insert(0, ".")
import compressed_probe as cp  # noqa: E402


def main():
    for n in (13, 14, 15, 16, 17, 18):
        rng = random.Random(n)
        adjacency = [set() for _ in range(n)]
        for u in range(n):
            for v in range(u + 1, n):
                if rng.random() < 0.5:
                    adjacency[u].add(v)
                    adjacency[v].add(u)
        t0 = time.perf_counter()
        chromatic, colours, clique = cp._exact_colouring(n, adjacency)
        dt = time.perf_counter() - t0
        print(f"n={n} chromatic={chromatic} clique={clique} time={dt:.2f}s")


if __name__ == "__main__":
    main()
