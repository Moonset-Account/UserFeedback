"""端到端演示：多机重复项合并 -> 独立位带 -> 暂停/续跑 -> 结果取回。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fractions import Fraction

from stochastic_rounding import StochasticRounder, fair_bits


def main() -> None:
    rd = StochasticRounder()
    rd.submit_shard(10, "grad",
                    [("c1", Fraction(1, 3)), ("c2", Fraction(-5, 2))],
                    worker="w0", shard_id="s0")
    rd.submit_shard(10, "grad",
                    [("c1", Fraction(1, 6)), ("c3", Fraction(7))],
                    worker="w1", shard_id="s1")
    rd.submit_shard(10, "grad", [("c1", Fraction(1, 2))],
                    worker="w2", shard_id="s2")
    rd.submit_shard(10, "grad", [("c1", Fraction(1, 6))],
                    worker="w2-retry", shard_id="s2")

    print("c1 merged =", rd.get_result(10, "grad", "c1").value)
    print("c2 merged =", rd.get_result(10, "grad", "c2").value)
    print("c3 merged =", rd.get_result(10, "grad", "c3").value)

    rd.append_bits(10, "grad", "c2", fair_bits(7, 4))
    rd.append_bits(10, "grad", "c3", "110")
    out = rd.process(10, "grad")
    for coord, res in out.items():
        print(coord, res.status, "result=", res.result,
              "consumed=", res.bits_consumed,
              "floor/ceil=", res.floor_value, res.ceil_value)
    print("stats:", rd.stats())
    print("c3 bits still buffered:", rd.pending_bits(10, "grad", "c3"))


if __name__ == "__main__":
    main()
