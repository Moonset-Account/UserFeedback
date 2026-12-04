"""合并语义测试：重复发片、换并行度、换序归并、分片幂等、独立位带。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from stochastic_rounding import (  # noqa: E402
    Status,
    StochasticRounder,
    stochastic_round_once,
    fair_bits,
)


def build_and_run(shards, bits_by_coord, step=0, tensor="g"):
    """辅助：按给定分片序列建算子、喂位带、跑完全部坐标，返回结果字典。"""
    rd = StochasticRounder()
    for idx, (worker, items) in enumerate(shards):
        rd.submit_shard(step, tensor, items, worker=worker, shard_id=("s", idx))
    for coord, bits in bits_by_coord.items():
        rd.append_bits(step, tensor, coord, bits)
    return rd.process(step, tensor), rd


class TestMergeBasic(unittest.TestCase):
    def test_duplicate_coordinates_sum_exactly(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [
            ("c", Fraction(1, 3)),
            ("c", Fraction(1, 6)),
        ], worker="w0")
        rd.submit_shard(0, "g", [
            ("c", Fraction(1, 2)),
        ], worker="w1")
        res = rd.get_result(0, "g", "c")
        self.assertEqual(res.value, Fraction(1))        # 1/3+1/6+1/2 = 1
        rd.append_bits(0, "g", "c", "1")                # 整数不消费
        out = rd.process_coordinate(0, "g", "c")
        self.assertEqual(out.result, 1)
        self.assertEqual(out.bits_consumed, 0)

    def test_merge_noninteger_then_round(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("c", Fraction(1, 4))], worker="w0")
        rd.submit_shard(0, "g", [("c", Fraction(1, 4))], worker="w1")
        rd.append_bits(0, "g", "c", "0")
        out = rd.process_coordinate(0, "g", "c")
        # 合并为 1/2，位 0 -> UP -> 1
        self.assertEqual(out.value, Fraction(1, 2))
        self.assertEqual(out.result, 1)


class TestParallelismInvariant(unittest.TestCase):
    """同一步换并行度：同样的全局位带必须得到完全相同的结果。"""

    def setUp(self):
        self.coords = ["a", "b", "c", "d"]
        # 每个坐标的总量是若干分数之和
        self.totals = {
            "a": [Fraction(1, 3), Fraction(1, 6), Fraction(-1, 6)],
            "b": [Fraction(2, 5), Fraction(3, 5)],
            "c": [Fraction(-3, 4), Fraction(1, 2)],
            "d": [Fraction(7, 8)],
        }
        self.bits = {c: fair_bits(seed=100 + i, n=12) for i, c in enumerate(self.coords)}

    def _run_with_partition(self, partition_fn):
        rd = StochasticRounder()
        shard_no = 0
        for worker, items in partition_fn():
            rd.submit_shard(0, "g", items, worker=worker, shard_id=shard_no)
            shard_no += 1
        for c, bits in self.bits.items():
            rd.append_bits(0, "g", c, bits)
        return rd.process(0, "g")

    def test_one_worker_vs_four_workers(self):
        all_items = [(c, v) for c, vals in self.totals.items() for v in vals]

        def single():
            return [("w0", list(all_items))]

        def four():
            shards = []
            for i, (c, vals) in enumerate(self.totals.items()):
                shards.append((f"w{i}", [(c, v) for v in vals]))
            return shards

        r1 = self._run_with_partition(single)
        r4 = self._run_with_partition(four)
        for c in self.coords:
            self.assertEqual(r1[c].result, r4[c].result, c)
            self.assertEqual(r1[c].bits_consumed, r4[c].bits_consumed, c)
            self.assertEqual(r1[c].value, r4[c].value, c)

    def test_split_each_tensor_value_across_more_shards(self):
        # 把每个值再拆成两半（分母翻倍），合并结果必须不变
        def fine():
            shards = []
            k = 0
            for c, vals in self.totals.items():
                for v in vals:
                    half = v / 2
                    shards.append((f"w{k % 3}", [(c, half), (c, half)]))
                    k += 1
            return shards

        def coarse():
            return [("w0", [(c, v) for c, vals in self.totals.items() for v in vals])]

        r_fine = self._run_with_partition(fine)
        r_coarse = self._run_with_partition(coarse)
        for c in self.coords:
            self.assertEqual(r_fine[c], r_coarse[c])

    def test_matches_stateless_reference(self):
        all_items = [(c, v) for c, vals in self.totals.items() for v in vals]
        results, _ = build_and_run(
            [("w0", all_items)], self.bits
        )
        for c in self.coords:
            total = sum(self.totals[c], Fraction(0))
            ref_result, ref_consumed, ref_status = stochastic_round_once(total, self.bits[c])
            self.assertEqual(results[c].result, ref_result, c)
            self.assertEqual(results[c].bits_consumed, ref_consumed, c)
            self.assertEqual(results[c].status, ref_status, c)


class TestReorderMerge(unittest.TestCase):
    """换序归并：分片到达顺序、分片内坐标顺序都不影响结果。"""

    def test_arrival_order_permutation(self):
        base = [
            ("w0", [("c", Fraction(1, 7)), ("d", Fraction(2, 7))]),
            ("w1", [("c", Fraction(2, 7)), ("e", Fraction(1, 2))]),
            ("w2", [("c", Fraction(4, 7))]),
        ]
        bits = {"c": fair_bits(1, 10), "d": fair_bits(2, 10), "e": fair_bits(3, 10)}

        def run(order):
            rd = StochasticRounder()
            for sid, shard in [(i, base[i]) for i in order]:
                worker, items = shard
                rd.submit_shard(0, "g", list(reversed(items)) if sid % 2 else items,
                                worker=worker, shard_id=sid)
            for c, b in bits.items():
                rd.append_bits(0, "g", c, b)
            return rd.process(0, "g")

        import itertools
        ref = run((0, 1, 2))
        for perm in itertools.permutations((0, 1, 2)):
            got = run(perm)
            for c in bits:
                self.assertEqual(got[c].result, ref[c].result, (perm, c))
                self.assertEqual(got[c].bits_consumed, ref[c].bits_consumed, (perm, c))

    def test_interleaved_shard_delivery(self):
        # 同一坐标的贡献交错到达
        rd_a = StochasticRounder()
        rd_b = StochasticRounder()
        plan_a = [
            [("c", Fraction(1, 5))],
            [("c", Fraction(2, 5))],
            [("c", Fraction(1, 5))],
        ]
        plan_b = [
            [("c", Fraction(1, 5)), ("c", Fraction(2, 5))],
            [("c", Fraction(1, 5))],
        ]
        for i, items in enumerate(plan_a):
            rd_a.submit_shard(0, "g", items, shard_id=f"a{i}")
        for i, items in enumerate(plan_b):
            rd_b.submit_shard(0, "g", items, shard_id=f"b{i}")
        for rd in (rd_a, rd_b):
            rd.append_bits(0, "g", "c", "001")
            rd.process(0, "g")
        self.assertEqual(rd_a.get_result(0, "g", "c").result,
                         rd_b.get_result(0, "g", "c").result)
        self.assertEqual(rd_a.get_result(0, "g", "c").value, Fraction(4, 5))


class TestShardIdempotency(unittest.TestCase):
    """重复发片：带 shard_id 的重发被幂等忽略；不带 id 的累加。"""

    def test_duplicate_shard_id_ignored(self):
        rd = StochasticRounder()
        items = [("c", Fraction(1, 3))]
        rd.submit_shard(0, "g", items, worker="w0", shard_id="batch-7")
        rd.submit_shard(0, "g", items, worker="w0-retry", shard_id="batch-7")
        rd.submit_shard(0, "g", items, worker="w1", shard_id="batch-8")
        res = rd.get_result(0, "g", "c")
        self.assertEqual(res.value, Fraction(2, 3))

    def test_without_shard_id_every_submission_counts(self):
        rd = StochasticRounder()
        items = [("c", Fraction(1, 3))]
        rd.submit_shard(0, "g", items)
        rd.submit_shard(0, "g", items)
        res = rd.get_result(0, "g", "c")
        self.assertEqual(res.value, Fraction(2, 3))


class TestIndependentStreams(unittest.TestCase):
    """位带按 (step, tensor, coordinate) 独立；同值不同位带可得到不同结果。"""

    def test_same_value_different_streams(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("x", Fraction(1, 2)), ("y", Fraction(1, 2))])
        rd.append_bits(0, "g", "x", "0")   # UP
        rd.append_bits(0, "g", "y", "1")   # DOWN
        out = rd.process(0, "g")
        self.assertEqual(out["x"].result, 1)
        self.assertEqual(out["y"].result, 0)

    def test_step_and_tensor_isolation(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("c", Fraction(1, 2))])
        rd.submit_shard(1, "g", [("c", Fraction(1, 2))])
        rd.submit_shard(0, "h", [("c", Fraction(1, 2))])
        rd.append_bits(0, "g", "c", "0")
        rd.append_bits(1, "g", "c", "1")
        rd.append_bits(0, "h", "c", "1")
        rd.process()
        self.assertEqual(rd.get_result(0, "g", "c").result, 1)
        self.assertEqual(rd.get_result(1, "g", "c").result, 0)
        self.assertEqual(rd.get_result(0, "h", "c").result, 0)

    def test_tuple_and_list_coordinates_equivalent(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [((1, 2), Fraction(1, 2))])
        rd.append_bits(0, "g", [1, 2], "0")
        out = rd.process_coordinate(0, "g", [1, 2])  # list 坐标归一化为 tuple
        self.assertEqual(out.result, 1)
        self.assertEqual(rd.coordinates(0, "g"), [(1, 2)])

    def test_incremental_bits_equivalent_to_batch(self):
        # 同一位带分两次追加 vs 一次追加
        rd1, rd2 = StochasticRounder(), StochasticRounder()
        for rd in (rd1, rd2):
            rd.submit_shard(0, "g", [("c", Fraction(3, 7))], shard_id="s")
        rd1.append_bits(0, "g", "c", "010")
        rd1.append_bits(0, "g", "c", "110")
        rd2.append_bits(0, "g", "c", "010110")
        r1 = rd1.process_coordinate(0, "g", "c")
        r2 = rd2.process_coordinate(0, "g", "c")
        self.assertEqual(r1.result, r2.result)
        self.assertEqual(r1.bits_consumed, r2.bits_consumed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
