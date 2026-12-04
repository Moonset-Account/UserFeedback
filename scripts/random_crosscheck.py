"""额外的随机化交叉验证（不作为常规单测断言的一部分，可独立运行）。

对 width=4 的随机实例用穷举参考解比对；对 32 位稀疏实例做 LCP 与
禁用区不变量检查并计时。
"""

import itertools
import random
import sys
import time

sys.path.insert(0, ".")
from pseudonym_allocator import Prefix, allocate, lcp_length


def brute_force_optimal(width, sources, forbidden, fixed):
    def hit(addr):
        return any(addr >> (width - p.length) == p.value for p in forbidden)

    free = sorted(s for s in sources if s not in fixed)
    used = set(fixed.values())
    if len(used) != len(fixed) or any(hit(d) for d in fixed.values()):
        return None
    available = [a for a in range(1 << width) if a not in used and not hit(a)]
    if len(available) < len(free):
        return None
    best = None
    for combo in itertools.combinations(available, len(free)):
        for perm in itertools.permutations(combo):
            m = dict(fixed)
            m.update(dict(zip(free, perm)))
            if all(
                lcp_length(m[a], m[b], width) == lcp_length(a, b, width)
                for a, b in itertools.combinations(sorted(sources), 2)
            ):
                seq = tuple(m[s] for s in sorted(sources))
                if best is None or seq < best:
                    best = seq
    return dict(zip(sorted(sources), best)) if best else None


def main():
    rng = random.Random(20261205)
    width = 4
    trials = 200
    mismatches = 0
    infeasible = 0
    for t in range(trials):
        k = rng.randint(1, 6)
        sources = sorted(rng.sample(range(1 << width), k))
        forbidden = []
        if rng.random() < 0.7:
            flen = rng.randint(1, 3)
            forbidden = [Prefix(rng.randrange(1 << flen), flen)]
        fixed = {}
        if rng.random() < 0.6:
            for s in rng.sample(sources, rng.randint(1, min(2, k))):
                fixed[s] = rng.randrange(1 << width)

        result = allocate(width, sources, forbidden, fixed)
        expected = brute_force_optimal(width, sources, forbidden, fixed)
        if expected is None:
            infeasible += 1
            if result.success:
                mismatches += 1
                print("FALSE POSITIVE trial", t, sources, forbidden, fixed, result.full_assignment)
        else:
            if not result.success or result.full_assignment != expected:
                mismatches += 1
                print("MISMATCH trial", t, "lib", result.full_assignment, "bf", expected)

    print(f"width=4 random: {trials} trials, {infeasible} infeasible, {mismatches} mismatches")

    # 32 位稀疏性能与不变量
    addrs = rng.sample(range(1 << 32), 200)
    t0 = time.perf_counter()
    r = allocate(32, addrs, forbidden_prefixes=[Prefix(0xC0, 8), Prefix(0, 6)])
    dt = time.perf_counter() - t0
    assert r.success, r.conflict
    vals = list(r.full_assignment.values())
    assert len(vals) == len(set(vals))
    for a, b in itertools.combinations(sorted(r.full_assignment), 2):
        assert lcp_length(r.full_assignment[a], r.full_assignment[b], 32) == lcp_length(a, b, 32)
    for v in vals:
        assert v >> 26 != 0  # 0/6 禁用
        assert v >> 24 != 0xC0
    print(f"32-bit / 200 records: OK in {dt*1000:.1f} ms")


if __name__ == "__main__":
    main()
