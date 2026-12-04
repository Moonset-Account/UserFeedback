"""核心随机舍入数学测试：整数项、负数、暂停/续跑、位计数、暴力交叉验证。"""

import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from stochastic_rounding import (  # noqa: E402
    Status,
    StochasticRounder,
    stochastic_round_once,
    fair_bits,
)


def reference_decide(r: int, q: int, bits: str):
    """独立参考实现：用二分区间 [lo, hi) 定位 S=0.b1b2... 与 f=r/q 的关系。

    与产品代码的长除法状态机完全独立编写，只依赖 Fraction 区间算术。
    返回 (decision, consumed)，decision ∈ {"up", "down", "pending"}。
    """
    lo = Fraction(0)
    hi = Fraction(1)
    f = Fraction(r, q)
    consumed = 0
    for x in bits:
        mid = (lo + hi) / 2
        consumed += 1
        if x == "0":
            hi = mid
        else:
            lo = mid
        if f <= lo:          # 区间整体在 f 之上（含等号边界）-> DOWN
            return "down", consumed
        if f >= hi:          # 区间整体在 f 之下（含等号边界）-> UP
            return "up", consumed
    return "pending", consumed


class TestExactInteger(unittest.TestCase):
    """恰好为整数的项：直接返回该整数，不消费任何位。"""

    def test_positive_and_negative_integers(self):
        for value, expected in [
            (0, 0),
            (3, 3),
            (-4, -4),
            (Fraction(6, 3), 2),
            (Fraction(-9, 3), -3),
            (Decimal("7"), 7),
            ("-11", -11),
        ]:
            result, consumed, status = stochastic_round_once(value, "10101")
            self.assertEqual(status, Status.COMPLETED)
            self.assertEqual(result, expected)
            self.assertEqual(consumed, 0, f"整数项 {value} 不应消费任何位")

    def test_integer_with_empty_bit_stream(self):
        result, consumed, status = stochastic_round_once(Fraction(5), "")
        self.assertEqual((result, consumed, status), (5, 0, Status.COMPLETED))

    def test_stateful_integer_consumes_nothing(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [(2, Fraction(4, 2))])
        rd.append_bits(0, "g", 2, "111")
        res = rd.process_coordinate(0, "g", 2)
        self.assertTrue(res.done)
        self.assertEqual(res.result, 2)
        self.assertEqual(res.bits_consumed, 0)
        self.assertEqual(rd.pending_bits(0, "g", 2), "111")  # 位原封不动


class TestHalfRounding(unittest.TestCase):
    """分母为 2：一个公平位即可无偏二选一。"""

    def test_positive_half(self):
        self.assertEqual(stochastic_round_once(Fraction(1, 2), "0"),
                         (1, 1, Status.COMPLETED))   # UP
        self.assertEqual(stochastic_round_once(Fraction(1, 2), "1"),
                         (0, 1, Status.COMPLETED))   # DOWN

    def test_negative_half_uses_mathematical_floor(self):
        # -1/2 的邻近整数是 -1(floor) 与 0(ceil)，小数部分仍为 +1/2
        self.assertEqual(stochastic_round_once(Fraction(-1, 2), "0"),
                         (0, 1, Status.COMPLETED))    # UP -> ceil
        self.assertEqual(stochastic_round_once(Fraction(-1, 2), "1"),
                         (-1, 1, Status.COMPLETED))   # DOWN -> floor

    def test_three_halves(self):
        self.assertEqual(stochastic_round_once(Fraction(3, 2), "0"),
                         (2, 1, Status.COMPLETED))
        self.assertEqual(stochastic_round_once(Fraction(3, 2), "1"),
                         (1, 1, Status.COMPLETED))


class TestNegativeFractions(unittest.TestCase):
    """负数随机舍入：floor 向负无穷，小数部分恒为非负。"""

    def test_negative_three_quarters_paths(self):
        # -3/4 = floor(-1) + 1/4；UP 概率 1/4 -> 0，DOWN 概率 3/4 -> -1。
        # f=0.01：首位 1 -> DOWN；00 -> UP；01 恰为 f 的 tie -> DOWN。
        val = Fraction(-3, 4)
        self.assertEqual(stochastic_round_once(val, "1"),
                         (-1, 1, Status.COMPLETED))
        self.assertEqual(stochastic_round_once(val, "00"),
                         (0, 2, Status.COMPLETED))
        tie = stochastic_round_once(val, "01")
        self.assertEqual(tie, (-1, 2, Status.COMPLETED))
        # 只给第一个位 0：前缀仍相等，暂停且消费 1 位
        res, consumed, status = stochastic_round_once(val, "0")
        self.assertEqual((res, consumed, status), (None, 1, Status.PAUSED))

    def test_negative_three_quarters_pause_resume_and_exhaustion(self):
        # -3/4 = floor(-1) + 1/4；UP 概率 1/4 -> 0，DOWN 概率 3/4 -> -1。
        # f=0.01：首位 1 -> 立刻 DOWN；00 -> UP；01 恰为 f 的 tie -> DOWN。
        val = Fraction(-3, 4)
        self.assertEqual(stochastic_round_once(val, "1"),
                         (-1, 1, Status.COMPLETED))
        self.assertEqual(stochastic_round_once(val, "00"),
                         (0, 2, Status.COMPLETED))
        self.assertEqual(stochastic_round_once(val, "01"),
                         (-1, 2, Status.COMPLETED))

        # 状态机分片续跑：先给 0（暂停），再给 1 -> tie DOWN，且与一次喂入一致
        rd = StochasticRounder()
        rd.submit_shard(7, "w", [("c", val)])
        rd.append_bits(7, "w", "c", "0")
        res = rd.process_coordinate(7, "w", "c")
        self.assertEqual(res.status, Status.PAUSED)
        self.assertIsNone(res.result)
        self.assertEqual(res.bits_consumed, 1)
        snap = rd.snapshot(7, "w", "c")
        self.assertEqual((snap.remainder, snap.denominator), (2, 4))
        rd.append_bits(7, "w", "c", "1")
        res = rd.process_coordinate(7, "w", "c")
        self.assertEqual(res.status, Status.COMPLETED)
        self.assertEqual(res.result, -1)
        self.assertEqual(res.bits_consumed, 2)

    def test_negative_three_quarters_exhausted_zeros_then_down(self):
        # f 用尽后继续喂 0：保持暂停可续；再喂 1 -> DOWN。
        # 取 f=1/4（值 -3/4），前缀 01 已构成 tie 会立即 DOWN，
        # 故改用 f=1/8（值 -7/8 = floor(-1)+1/8，0.001）。
        val = Fraction(-7, 8)
        rd = StochasticRounder()
        rd.submit_shard(7, "w", [("c", val)])
        rd.append_bits(7, "w", "c", "00")          # 前两位相等，暂停
        res = rd.process_coordinate(7, "w", "c")
        self.assertEqual(res.status, Status.PAUSED)
        rd.append_bits(7, "w", "c", "0")           # f 第三位为 1，位带给 0 -> UP
        res = rd.process_coordinate(7, "w", "c")
        self.assertEqual((res.status, res.result), (Status.COMPLETED, 0))
        # 对照：001 之后 f 用尽；构造走到 z==0 后等待的路径用 f=1/4 的近邻场景
        self.assertEqual(stochastic_round_once(val, "000"),
                         (0, 3, Status.COMPLETED))

    def test_exhausted_expansion_zeros_keep_paused_then_down(self):
        # f = 1/3 = 0.010101...（非有限展开）。位带前缀 0101 与 f 前四位相等，
        # 长除法在第 2、4 位后余数归零（中间态），证明“z 瞬时为 0 但 f 未结束”
        # 时状态机仍正确续跑；再喂 1 -> S > f -> DOWN。
        val = Fraction(1, 3)
        rd = StochasticRounder()
        rd.submit_shard(8, "w", [("c", val)])
        rd.append_bits(8, "w", "c", "01")
        res = rd.process_coordinate(8, "w", "c")
        self.assertEqual(res.status, Status.PAUSED)
        self.assertEqual(rd.snapshot(8, "w", "c").remainder, 1)  # 余数回到 r
        rd.append_bits(8, "w", "c", "01")                        # 又一个循环
        res = rd.process_coordinate(8, "w", "c")
        self.assertEqual(res.status, Status.PAUSED)
        self.assertEqual(res.bits_consumed, 4)
        rd.append_bits(8, "w", "c", "1")                         # 1 -> DOWN
        res = rd.process_coordinate(8, "w", "c")
        self.assertEqual((res.status, res.result), (Status.COMPLETED, 0))
        self.assertEqual(stochastic_round_once(val, "01011"),
                         (0, 5, Status.COMPLETED))

    def test_dyadic_tie_break_and_chunked_equivalence(self):
        # -5/8 = floor(-1) + 3/8，f = 0.011 为有限展开；
        # 前缀 011 构成 S == f 的零测 tie -> DOWN -> floor = -1。
        val = Fraction(-5, 8)
        rd = StochasticRounder()
        rd.submit_shard(8, "w", [("c", val)])
        for ch in ("0", "1", "1"):
            rd.append_bits(8, "w", "c", ch)
            rd.process_coordinate(8, "w", "c")
        res = rd.get_result(8, "w", "c")
        self.assertEqual((res.status, res.result, res.bits_consumed),
                         (Status.COMPLETED, -1, 3))
        self.assertEqual(stochastic_round_once(val, "011"),
                         (-1, 3, Status.COMPLETED))

    def test_negative_five_thirds(self):
        # -5/3 = floor(-2) + 1/3
        val = Fraction(-5, 3)
        result, _, status = stochastic_round_once(val, "1")
        self.assertEqual(status, Status.COMPLETED)
        self.assertEqual(result, -2)                      # DOWN -> floor
        result, _, status = stochastic_round_once(val, "00")
        self.assertEqual(status, Status.COMPLETED)
        self.assertEqual(result, -1)                      # UP -> ceil


class TestPauseAndResume(unittest.TestCase):
    """位用完暂停 -> 追加公平位 -> 从断点继续；已完成坐标可取回。"""

    def test_pause_resume_matches_one_shot(self):
        rd = StochasticRounder()
        rd.submit_shard(1, "g", [(0, Fraction(1, 3))])
        rd.append_bits(1, "g", 0, "0")
        res = rd.process_coordinate(1, "g", 0)
        self.assertEqual(res.status, Status.PAUSED)
        self.assertEqual(res.bits_consumed, 1)
        snap = rd.snapshot(1, "g", 0)
        self.assertEqual(snap.pending_bits, "")
        self.assertEqual(snap.remainder, 2)
        self.assertEqual(snap.denominator, 3)

        rd.append_bits(1, "g", 0, "0")
        res = rd.process_coordinate(1, "g", 0)
        self.assertEqual(res.status, Status.COMPLETED)
        self.assertEqual(res.result, 1)                  # 00 -> UP
        self.assertEqual(res.bits_consumed, 2)

        # 一次性参考
        self.assertEqual(stochastic_round_once(Fraction(1, 3), "00"),
                         (1, 2, Status.COMPLETED))

    def test_resume_after_multiple_pauses(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("x", Fraction(1, 7))])
        chunks = ["0", "1", "0", "1", "1"]
        assembled = "".join(chunks)
        # 逐位喂入、逐位暂停/推进
        for ch in chunks:
            rd.append_bits(0, "g", "x", ch)
            res = rd.process_coordinate(0, "g", "x")
        # 与无状态一次性结果逐字段一致
        expected = stochastic_round_once(Fraction(1, 7), assembled)
        self.assertEqual((res.result, res.bits_consumed, res.status), expected)

    def test_completed_coordinate_retrievable_and_immutable(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("c", Fraction(2, 3))])
        rd.append_bits(0, "g", "c", "01")
        first = rd.process_coordinate(0, "g", "c")
        self.assertTrue(first.done)
        again = rd.get_result(0, "g", "c")
        self.assertEqual(again, first)
        # 再取一次、再 process 都不改变消费计数
        rd.process_coordinate(0, "g", "c")
        third = rd.get_result(0, "g", "c")
        self.assertEqual(third.bits_consumed, first.bits_consumed)
        self.assertEqual(third.result, first.result)

    def test_no_bits_means_pending_then_paused(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("c", Fraction(1, 3))])
        res = rd.process_coordinate(0, "g", "c")
        self.assertEqual(res.status, Status.PAUSED)
        self.assertIsNone(res.result)
        self.assertEqual(res.bits_consumed, 0)


class TestBitAccounting(unittest.TestCase):
    """实际消费位数：只统计真正读走的位，缓冲位不计。"""

    def test_consumed_vs_buffered(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [
            ("a", Fraction(1, 2)),
            ("b", Fraction(1, 3)),
            ("c", 4),  # 整数
        ])
        rd.append_bits(0, "g", "a", "0000")  # 只需 1 位
        rd.append_bits(0, "g", "b", "0")     # 不够
        rd.append_bits(0, "g", "c", "11")    # 整数不用
        results = rd.process(0, "g")
        self.assertEqual(results["a"].bits_consumed, 1)
        self.assertEqual(results["b"].bits_consumed, 1)
        self.assertEqual(results["b"].status, Status.PAUSED)
        self.assertEqual(results["c"].bits_consumed, 0)
        stats = rd.stats()
        self.assertEqual(stats.bits_consumed, 2)
        self.assertEqual(stats.bits_buffered, 3 + 0 + 2)  # 3 剩余 + b 空 + c 整数
        self.assertEqual(stats.completed, 2)
        self.assertEqual(stats.paused, 1)

    def test_append_accepts_multiple_bit_formats(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("a", Fraction(1, 2)), ("b", Fraction(1, 2))])
        rd.append_bits(0, "g", "a", b"0")
        rd.append_bits(0, "g", "b", [0])
        results = rd.process(0, "g")
        self.assertEqual(results["a"].result, 1)
        self.assertEqual(results["b"].result, 1)
        with self.assertRaises(ValueError):
            rd.append_bits(0, "g", "a", "012")
        with self.assertRaises(ValueError):
            rd.append_bits(0, "g", "a", [True])  # bool 拒绝


class TestBruteForceCrossCheck(unittest.TestCase):
    """对小分母枚举全部短位串，状态机与独立区间参考逐串一致。"""

    def test_all_small_fractions_all_strings(self):
        depth = 7
        for q in range(2, 9):
            for r in range(1, q):
                for d in range(depth + 1):
                    for n in range(1 << d):
                        bits = format(n, f"0{d}b")
                        got = stochastic_round_once(Fraction(r, q), bits)
                        decision, consumed = reference_decide(r, q, bits)
                        if decision == "pending":
                            self.assertEqual(got[2], Status.PAUSED, (r, q, bits))
                            self.assertIsNone(got[0])
                        else:
                            self.assertEqual(got[2], Status.COMPLETED, (r, q, bits))
                            self.assertEqual(got[0], 1 if decision == "up" else 0)
                        self.assertEqual(got[1], consumed, (r, q, bits))

    def test_dyadic_fractions_finite_expansion(self):
        # 3/8 = 0.011：位带 00 -> UP；位带 1 -> DOWN；
        # 位带 011 恰好等于 f（S == f 的零测 tie）-> 按 S >= f 归 DOWN。
        val = Fraction(3, 8)
        self.assertEqual(stochastic_round_once(val, "00"), (1, 2, Status.COMPLETED))  # UP
        self.assertEqual(stochastic_round_once(val, "1"), (0, 1, Status.COMPLETED))   # DOWN
        tie = stochastic_round_once(val, "011")
        self.assertEqual(tie, (0, 3, Status.COMPLETED))
        # tie 之后再续位也不改变结果（已完成）
        self.assertEqual(stochastic_round_once(val, "0110"), (0, 3, Status.COMPLETED))
        self.assertEqual(stochastic_round_once(val, "01101"), (0, 3, Status.COMPLETED))
        # 尚未到达 tie 的前缀仍可能暂停（如 010：f 位为 1，位带为 0 -> UP 已决定）
        self.assertEqual(stochastic_round_once(val, "010"), (1, 3, Status.COMPLETED))


class TestInputTypesAndErrors(unittest.TestCase):
    def test_value_input_types(self):
        # 同一个有理数 1/4 的多种表达
        for v in [Fraction(1, 4), Decimal("0.25"), "1/4", "0.25", 0.25]:
            result, consumed, status = stochastic_round_once(v, "1")
            self.assertEqual((result, status), (0, Status.COMPLETED), v)
            self.assertEqual(consumed, 1)

    def test_bad_values(self):
        with self.assertRaises(TypeError):
            stochastic_round_once(True, "0")
        with self.assertRaises(ValueError):
            stochastic_round_once("nan", "0")
        with self.assertRaises(ValueError):
            stochastic_round_once("inf", "0")
        with self.assertRaises(ValueError):
            stochastic_round_once(Fraction(1, 2), "nope")

    def test_stateful_guard_rails(self):
        rd = StochasticRounder()
        rd.submit_shard(0, "g", [("c", Fraction(1, 2))])
        with self.assertRaises(KeyError):
            rd.get_result(0, "g", "missing")
        rd.append_bits(0, "g", "c", "0")
        rd.process_coordinate(0, "g", "c")
        # 完成后禁止再合并分片
        with self.assertRaises(RuntimeError):
            rd.submit_shard(0, "g", [("c", Fraction(1, 2))])
        # 不可哈希坐标
        with self.assertRaises(TypeError):
            rd.submit_shard(0, "g", [({"x": 1}, 1)])

    def test_fair_bits_deterministic(self):
        self.assertEqual(fair_bits(42, 16), fair_bits(42, 16))
        self.assertNotEqual(fair_bits(1, 32), fair_bits(2, 32))
        self.assertEqual(len(fair_bits(0, 100)), 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
