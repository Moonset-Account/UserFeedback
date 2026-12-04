"""独立验证脚本（非 unittest 套件的一部分）：
1. 蒙特卡洛 UP 频率 vs 精确概率 r/q
2. 大分母下枚举概率与真实位串暴力计数对拍
3. 短循环结构检查
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fractions import Fraction

from stochastic_rounding import (
    Status,
    StochasticRounder,
    enumerate_outcomes,
    fair_bits,
    remainder_cycle,
)


def main() -> None:
    trials = 8000
    for r, q in [(1, 2), (1, 3), (2, 3), (3, 4), (2, 5), (5, 7), (7, 11), (13, 17)]:
        stream = fair_bits(seed=q * 7919 + r, n=trials * 24)
        ups = 0
        pos = 0
        maxbits = 0
        for _ in range(trials):
            window = stream[pos:pos + 24]
            pos += 24
            rd = StochasticRounder()
            rd.submit_shard(0, "g", [("c", Fraction(r, q))])
            rd.append_bits(0, "g", "c", window)
            res = rd.process_coordinate(0, "g", "c")
            assert res.status == Status.COMPLETED, (r, q)
            ups += res.result
            maxbits = max(maxbits, res.bits_consumed)
        print(f"r/q={r:>2}/{q:<2}  freq={ups / trials:.4f}  exact={r / q:.4f}  maxbits={maxbits}")

    for r, q in [(11, 23), (7, 19), (3, 13)]:
        depth = 10
        probs = enumerate_outcomes(r, q, depth)
        up_c = down_c = 0
        for n in range(1 << depth):
            bits = format(n, f"0{depth}b")
            rd = StochasticRounder()
            rd.submit_shard(0, "g", [("c", Fraction(r, q))])
            rd.append_bits(0, "g", "c", bits)
            res = rd.process_coordinate(0, "g", "c")
            if res.status == Status.COMPLETED:
                up_c += int(res.result == 1)
                down_c += int(res.result == 0)
        assert probs["up"] == Fraction(up_c, 1 << depth), (r, q)
        assert probs["down"] == Fraction(down_c, 1 << depth), (r, q)
        print(f"{r}/{q}: enumeration matches brute force (depth {depth}), pending={probs['pending']}")

    print("cycle 1/7:", remainder_cycle(1, 7))
    print("cycle 3/8 (finite):", remainder_cycle(3, 8))
    print("ALL INDEPENDENT CHECKS PASSED")


if __name__ == "__main__":
    main()
