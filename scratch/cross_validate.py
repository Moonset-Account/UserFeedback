"""Independent large-scale cross-validation (local synthetic data only)."""

import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from offset_index import OffsetIndex  # noqa: E402


def brute_count(items):
    """Full-trie build, subtree minima, weighted interning (independent)."""
    trie = {}
    counter = [0]

    def new_node():
        nid = counter[0]
        counter[0] += 1
        trie[nid] = {"t": None, "e": {}}
        return nid

    root = new_node()
    for key, offset in items:
        node = root
        for b in key:
            if b not in trie[node]["e"]:
                trie[node]["e"][b] = new_node()
            node = trie[node]["e"][b]
        trie[node]["t"] = offset

    minimum = {}

    def compute_min(nid):
        if nid in minimum:
            return minimum[nid]
        values = []
        if trie[nid]["t"] is not None:
            values.append(trie[nid]["t"])
        values.extend(compute_min(c) for c in trie[nid]["e"].values())
        minimum[nid] = min(values)
        return minimum[nid]

    compute_min(root)

    canonical = {}
    remap = {}

    def intern(nid):
        if nid in remap:
            return remap[nid]
        tail_key = (
            None
            if trie[nid]["t"] is None
            else trie[nid]["t"] - minimum[nid]
        )
        signature = (
            tail_key,
            tuple(
                (
                    b,
                    intern(trie[nid]["e"][b]),
                    minimum[trie[nid]["e"][b]] - minimum[nid],
                )
                for b in sorted(trie[nid]["e"])
            ),
        )
        if signature not in canonical:
            canonical[signature] = len(canonical)
        remap[nid] = canonical[signature]
        return remap[nid]

    intern(root)
    return len(canonical)


def main():
    rng = random.Random(99)
    failures = 0
    for trial in range(300):
        n = rng.randint(1, 120)
        alpha = tuple(range(256)) if trial % 3 == 0 else (0, 1, 2, 3)
        keys = set()
        while len(keys) < n:
            length = rng.randint(0, 8)
            keys.add(bytes(rng.choice(alpha) for _ in range(length)))
        ordered = sorted(keys)
        mode = rng.choice(["rand", "mono", "zero", "shift", "same"])
        if mode == "rand":
            offsets = [rng.randint(0, 10**6) for _ in ordered]
        elif mode == "mono":
            offsets = [rng.randint(0, 3) + i * rng.randint(0, 9)
                       for i in range(n)]
        elif mode == "zero":
            offsets = [0] * n
        elif mode == "shift":
            shift = rng.randint(1, 999)
            offsets = [
                rng.randint(0, 50) + (shift if k[:1] == b"\x03" else 0)
                for k in ordered
            ]
        else:
            offsets = [rng.randint(0, 5) for _ in ordered]
        items = list(zip(ordered, offsets))
        idx = OffsetIndex.build(items)

        for key, offset in items:
            if idx.get(key) != offset:
                failures += 1
                print("LOOKUP FAIL", trial, key)
                break
        if list(idx.items()) != items:
            failures += 1
            print("ENUM FAIL", trial)
        if idx.state_count() != brute_count(items):
            failures += 1
            print("MIN FAIL", trial, idx.state_count(), brute_count(items))
        for st in idx.states():
            if st.terminal is not None and st.tail() < 0:
                failures += 1
                print("TAIL NEG", trial)
            for edge in st.edges.values():
                if edge.delta < 0:
                    failures += 1
                    print("DELTA NEG", trial)

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.json")
            idx.save(path)
            loaded = OffsetIndex.load(path)
            if list(loaded.items()) != items:
                failures += 1
                print("RT FAIL", trial)
            if loaded.state_count() != idx.state_count():
                failures += 1
                print("RT COUNT FAIL", trial)
            path2 = os.path.join(tmp, "y.json")
            loaded.save(path2)
            if open(path, "rb").read() != open(path2, "rb").read():
                failures += 1
                print("RESAVE FAIL", trial)

    print("300 randomized trials, failures:", failures)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
