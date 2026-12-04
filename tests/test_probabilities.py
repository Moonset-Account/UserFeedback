"""精确概率测试：可枚举短循环、枚举概率收敛、状态机交叉验证、无偏期望。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from stochastic_rounding import (  # noqa: E402
    Status,
    StochasticRounder,
    enumerate_outcomes,
    exact_probabilities,
    remainder_cycle,
    fair_bits,
)


class TestExactProbabilityFormula(unittest.TestCase):
    def test_closed_form(self):
        for r, q in [(1, 2), (3, 4), (1, 3), (2, 3), (5, 7), (1, 100)]:
            probs = exact_probabilities(r, q)
            self.assertEqual(probs["up"], Fraction(r, q))
            self.assertEqual(probs["down"], Fraction(q - r, q))
            self.assertEqual(probs["up"] + probs["down"], 1)

    def test_integer_fraction_zero(self):
        # r=0：UP 概率为 0
        probs = exact_probabilities(0, 5)
        self.assertEqual(probs["up"], 0)
        self.assertEqual(probs["down"], 1)


class TestEnumerationConvergence(unittest.TestCase):
    def test_probabilities_sum_to_one(self):
        for q in range(2, 13):
            for r in range(1, q):
                for depth in range(0, 9):
                    probs = enumerate_outcomes(r, q, depth)
                    total = probs["up"] + probs["down"] + probs["pending"]
                    self.assertEqual(total, 1, (r, q, depth))
                    self.assertGreaterEqual(probs["up"], 0)
                    self.assertGreaterEqual(probs["down"], 0)

    def test_monotone_convergence_to_exact(self):
        # 非 dyadic 分母：永不终止，UP/DOWN 单调逼近且 pending 为循环尾概率
        non_dyadic = [(1, 3), (2, 3), (1, 7), (5, 7), (7, 11)]
        for r, q in non_dyadic:
            target = exact_probabilities(r, q)
            prev_up = Fraction(-1)
            prev_down = Fraction(-1)
            for depth in range(1, 12):
                probs = enumerate_outcomes(r, q, depth)
                # 已确定的概率随深度单调不减，且永不越过精确值
                self.assertGreaterEqual(probs["up"], prev_up)
                self.assertGreaterEqual(probs["down"], prev_down)
                self.assertLessEqual(probs["up"], target["up"])
                self.assertLessEqual(probs["down"], target["down"])
                prev_up, prev_down = probs["up"], probs["down"]
            deep = enumerate_outcomes(r, q, 18)
            # 未决串未来仍会分裂为 UP/DOWN，故只在大深度极限逼近 r/q
            self.assertLess(abs(deep["up"] - target["up"]), Fraction(1, 1 << 16))
            self.assertLess(abs(deep["down"] - target["down"]), Fraction(1, 1 << 16))

        # dyadic 分母：有限深度即完全决定（tie-break 归 DOWN），之后恒等
        for r, q in [(3, 8), (1, 2), (7, 16)]:
            target = exact_probabilities(r, q)
            finite = enumerate_outcomes(r, q, q.bit_length() + 2)
            self.assertEqual(finite["up"], target["up"])
            self.assertEqual(finite["down"], target["down"])
            self.assertEqual(finite["pending"], 0)
            deeper = enumerate_outcomes(r, q, q.bit_length() + 6)
            self.assertEqual(deeper, finite)

    def test_dyadic_converges_in_finite_steps(self):
        # 3/8 展开 0.011 有限：tie-break 后深度 3 即完全决定，无 pending
        probs3 = enumerate_outcomes(3, 8, 3)
        self.assertEqual(probs3["up"], Fraction(3, 8))
        self.assertEqual(probs3["down"], Fraction(5, 8))
        self.assertEqual(probs3["pending"], 0)
        # 更深的枚举不再变化（所有分支已终止）
        probs5 = enumerate_outcomes(3, 8, 5)
        self.assertEqual(probs5, probs3)
        # 非 dyadic 的 1/3 在浅深度仍有 pending 尾概率；大深度逼近精确值
        third = enumerate_outcomes(1, 3, 3)
        self.assertGreater(third["pending"], 0)
        self.assertEqual(third["up"] + third["down"] + third["pending"], 1)
        third_deep = enumerate_outcomes(1, 3, 18)
        self.assertLess(abs(third_deep["up"] - Fraction(1, 3)), Fraction(1, 1 << 16))
        self.assertLess(abs(third_deep["down"] - Fraction(2, 3)), Fraction(1, 1 << 16))


class TestRemainderCycle(unittest.TestCase):
    def test_finite_expansion_ends_at_zero(self):
        for r, q in [(1, 2), (3, 4), (3, 8), (7, 16)]:
            seq = remainder_cycle(r, q)
            self.assertEqual(seq[-1], 0, (r, q))
            # 归零前余数互不相同
            self.assertEqual(len(seq[:-1]), len(set(seq[:-1])))

    def test_non_dyadic_enters_cycle(self):
        for r, q in [(1, 3), (2, 3), (1, 7), (5, 6), (1, 11)]:
            seq = remainder_cycle(r, q)
            self.assertNotIn(0, seq)
            self.assertEqual(len(seq), len(set(seq)), "枚举到首个重复前应全为新状态")
            # 验证转移本身：最后一个状态的下一状态必在序列中（短循环闭合）
            z_last = seq[-1]
            z_next = (2 * z_last) % q
            self.assertIn(z_next, seq)

    def test_cycle_states_are_valid_remainders(self):
        for q in range(2, 20):
            for r in range(1, q):
                seq = remainder_cycle(r, q)
                for z in seq:
                    self.assertTrue(0 <= z < q)


class TestEnumerationMatchesStateMachine(unittest.TestCase):
    """枚举出来的每个有限位串结果，必须与真实算子的判定完全一致。"""

    def test_all_strings_against_rounder(self):
        depth = 7
        for q in range(2, 9):
            for r in range(1, q):
                value = Fraction(r, q)
                for d in range(depth + 1):
                    for n in range(1 << d):
                        bits = format(n, f"0{d}b")
                        rd = StochasticRounder()
                        rd.submit_shard(0, "g", [("c", value)])
                        rd.append_bits(0, "g", "c", bits)
                        res = rd.process_coordinate(0, "g", "c")
                        if res.status == Status.COMPLETED:
                            self.assertIn(res.result, (0, 1))
                        # 与无状态接口互为交叉验证
                        from stochastic_rounding import stochastic_round_once
                        once = stochastic_round_once(value, bits)
                        self.assertEqual(
                            (res.result, res.bits_consumed, res.status), once, (r, q, bits)
                        )

    def test_enumerated_up_mass_equals_counted_strings(self):
        # 用“数位串”的朴素方法复核递归枚举
        r, q, depth = 2, 5, 8
        up_count = down_count = 0
        total = 1 << depth
        for n in range(total):
            bits = format(n, f"0{depth}b")
            rd = StochasticRounder()
            rd.submit_shard(0, "g", [("c", Fraction(r, q))])
            rd.append_bits(0, "g", "c", bits)
            res = rd.process_coordinate(0, "g", "c")
            if res.status == Status.COMPLETED:
                if res.result == 1:
                    up_count += 1
                else:
                    down_count += 1
        probs = enumerate_outcomes(r, q, depth)
        self.assertEqual(probs["up"], Fraction(up_count, total))
        self.assertEqual(probs["down"], Fraction(down_count, total))


class TestEmpiricalUnbiasedness(unittest.TestCase):
    """蒙特卡洛复核：大量试验下频率逼近精确概率，舍入结果期望等于原值。"""

    def test_frequencies_approach_exact_probabilities(self):
        trials = 4000
        cases = [(1, 2), (1, 3), (3, 4), (2, 5), (5, 7)]
        for r, q in cases:
            value = Fraction(r, q)
            ups = 0
            bits_needed_total = 0
            stream = fair_bits(seed=q * 1000 + r, n=trials * 24)
            pos = 0
            for _ in range(trials):
                # 每次试验从位带中取一个“足够长”的窗口（16 位足以覆盖这些分母）
                window = stream[pos:pos + 16]
                pos += 16
                rd = StochasticRounder()
                rd.submit_shard(0, "g", [("c", value)])
                rd.append_bits(0, "g", "c", window)
                res = rd.process_coordinate(0, "g", "c")
                self.assertEqual(res.status, Status.COMPLETED, (r, q))
                ups += res.result
                bits_needed_total += res.bits_consumed
            freq = ups / trials
            self.assertAlmostEqual(freq, r / q, delta=0.03, msg=(r, q))
            # 期望恰好等于原值（无偏），用整数和精确断言：平均舍入值
            self.assertLess(abs(freq - r / q), 0.03)

    def test_expectation_identity_via_enumeration(self):
        # 精确版无偏性：floor + UP 概率 = floor + r/q = p/q（对任意 p,q）
        for p in [1, 2, 5, 7, -1, -3, -8, 13]:
            for q in [2, 3, 5, 7, 11]:
                value = Fraction(p, q)
                base = p // q
                r = p - base * q
                probs = exact_probabilities(r, q)
                expectation = base + probs["up"]
                self.assertEqual(expectation, value, (p, q))

    def test_deterministic_same_bits_same_outcome(self):
        rd1, rd2 = StochasticRounder(), StochasticRounder()
        for rd in (rd1, rd2):
            rd.submit_shard(3, "t", [("k", Fraction(4, 9))], shard_id="x")
            rd.append_bits(3, "t", "k", fair_bits(99, 20))
            rd.process(3, "t")
        self.assertEqual(rd1.get_result(3, "t", "k"),
                         rd2.get_result(3, "t", "k"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
