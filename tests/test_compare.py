"""compare_machines / accept_protocol 的合成数据单元测试。

所有 FSM 均为本地合成数据；期望值手工推导并用 Fraction 精确断言。
"""

from fractions import Fraction
import unittest

from acceptor import (
    FSM,
    Packet,
    SILENCE,
    Transition,
    accept_protocol,
    compare_machines,
    format_symbol,
    format_word,
    prefix_marginal,
)


def tr(source, target, probability, duration, packet_length=None):
    return Transition(source, target, probability, duration, packet_length)


class EquivalenceTests(unittest.TestCase):
    def test_identical_deterministic_machines_are_equivalent(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 1, 100),))
        result = compare_machines(fsm, fsm, window=1)
        self.assertTrue(result.equivalent)
        self.assertEqual(result.agreement_probability, Fraction(1))
        self.assertEqual(result.shortest_distinguishing_prefixes, ())

    def test_structurally_different_machines_same_visible_language(self):
        # 两台机器结构不同，但窗内可见分布完全一致：静默后出现 P7
        left = FSM(
            "s0",
            (
                tr("s0", "a", 1, 1),
                tr("a", "t", 1, 1, 7),
            ),
        )
        right = FSM("s0", (tr("s0", "t", 1, 2, 7),))
        result = compare_machines(left, right, window=2)
        self.assertTrue(result.equivalent)
        self.assertEqual(result.agreement_probability, Fraction(1))

    def test_zero_window_always_equivalent(self):
        left = FSM("s0", (tr("s0", "t", 1, 1, 100),))
        right = FSM("s0", (tr("s0", "u", 1, 1, 200),))
        result = compare_machines(left, right, window=0)
        self.assertTrue(result.equivalent)
        self.assertEqual(result.distribution_left, {(): Fraction(1)})
        self.assertEqual(result.distribution_right, {(): Fraction(1)})

    def test_truncated_unfinished_transmission_matches_silent_machine_end_mode(self):
        # d=3 发包转移在 W=2 处截断，end 模式下与 d=2 纯静默机器不可区分
        sender = FSM("s0", (tr("s0", "t", 1, 3, 100),))
        silent = FSM("s0", (tr("s0", "t", 1, 2),))
        result = compare_machines(sender, silent, window=2, emission="end")
        self.assertTrue(result.equivalent)

    def test_same_machines_diverge_under_start_emission_after_truncation(self):
        sender = FSM("s0", (tr("s0", "t", 1, 3, 100),))
        silent = FSM("s0", (tr("s0", "t", 1, 2),))
        result = compare_machines(sender, silent, window=2, emission="start")
        self.assertFalse(result.equivalent)
        prefixes = result.shortest_distinguishing_prefixes
        self.assertEqual(len(prefixes), 2)
        # 静默前缀排在包前缀之前
        self.assertEqual(prefixes[0].prefix, (SILENCE,))
        self.assertEqual(prefixes[0].probability_left, Fraction(0))
        self.assertEqual(prefixes[0].probability_right, Fraction(1))
        self.assertEqual(prefixes[1].prefix, (Packet(100),))
        self.assertEqual(prefixes[1].probability_left, Fraction(1))
        self.assertEqual(prefixes[1].probability_right, Fraction(0))
        self.assertEqual(result.agreement_probability, Fraction(0))


class DistinguishingPrefixTests(unittest.TestCase):
    def test_single_slot_stochastic_machines_prefixes_and_agreement(self):
        left = FSM(
            "s0",
            (
                tr("s0", "a", "1/2", 1, 10),
                tr("s0", "b", "1/2", 1, 20),
            ),
        )
        right = FSM(
            "s0",
            (
                tr("s0", "c", "1/4", 1, 10),
                tr("s0", "d", "3/4", 1, 20),
            ),
        )
        result = compare_machines(left, right, window=1)
        self.assertFalse(result.equivalent)
        self.assertEqual(result.agreement_probability, Fraction(3, 4))
        prefixes = result.shortest_distinguishing_prefixes
        self.assertEqual(len(prefixes), 2)
        # 包长升序：P(10) 在 P(20) 前
        self.assertEqual(prefixes[0].prefix, (Packet(10),))
        self.assertEqual(prefixes[0].probability_left, Fraction(1, 2))
        self.assertEqual(prefixes[0].probability_right, Fraction(1, 4))
        self.assertEqual(prefixes[1].prefix, (Packet(20),))
        self.assertEqual(prefixes[1].probability_left, Fraction(1, 2))
        self.assertEqual(prefixes[1].probability_right, Fraction(3, 4))

    def test_silence_sorts_before_packets_in_prefix_order(self):
        left = FSM(
            "s0",
            (
                tr("s0", "a", "1/2", 1),
                tr("s0", "b", "1/2", 1, 10),
            ),
        )
        right = FSM(
            "s0",
            (
                tr("s0", "c", "1/4", 1),
                tr("s0", "d", "3/4", 1, 10),
            ),
        )
        result = compare_machines(left, right, window=1)
        prefixes = result.shortest_distinguishing_prefixes
        self.assertEqual(prefixes[0].prefix, (SILENCE,))
        self.assertEqual(prefixes[0].probability_left, Fraction(1, 2))
        self.assertEqual(prefixes[0].probability_right, Fraction(1, 4))
        self.assertEqual(prefixes[1].prefix, (Packet(10),))
        self.assertEqual(result.agreement_probability, Fraction(3, 4))

    def test_shortest_prefix_can_be_longer_than_one_slot(self):
        # 两边第 1 个时隙都必然静默，分歧最早出现在第 2 个时隙
        left = FSM(
            "s0",
            (
                tr("s0", "s1", 1, 1),
                tr("s1", "t", 1, 1, 10),
            ),
        )
        right = FSM(
            "s0",
            (
                tr("s0", "s1", 1, 1),
                tr("s1", "a", "1/2", 1, 10),
                tr("s1", "b", "1/2", 1, 20),
            ),
        )
        result = compare_machines(left, right, window=2)
        self.assertFalse(result.equivalent)
        prefixes = result.shortest_distinguishing_prefixes
        self.assertEqual(len(prefixes), 2)
        self.assertEqual(len(prefixes[0].prefix), 2)  # 最短区分前缀长度为 2
        self.assertEqual(prefixes[0].prefix, (SILENCE, Packet(10)))
        self.assertEqual(prefixes[0].probability_left, Fraction(1))
        self.assertEqual(prefixes[0].probability_right, Fraction(1, 2))
        self.assertEqual(prefixes[1].prefix, (SILENCE, Packet(20)))
        self.assertEqual(prefixes[1].probability_left, Fraction(0))
        self.assertEqual(prefixes[1].probability_right, Fraction(1, 2))
        self.assertEqual(result.agreement_probability, Fraction(1, 2))

    def test_agreement_probability_four_ninths_exact(self):
        left = FSM(
            "s0",
            (
                tr("s0", "a", "1/9", 1, 10),
                tr("s0", "b", "8/9", 1, 20),
            ),
        )
        right = FSM(
            "s0",
            (
                tr("s0", "c", "2/3", 1, 10),
                tr("s0", "d", "1/3", 1, 20),
            ),
        )
        result = compare_machines(left, right, window=1)
        # min(1/9,2/3) + min(8/9,1/3) = 1/9 + 1/3 = 4/9
        self.assertEqual(result.agreement_probability, Fraction(4, 9))
        self.assertFalse(result.equivalent)

    def test_diamond_merge_visible_distributions_compare_equal(self):
        # 内部菱形合流后，左边与确定性右边的可见分布相同
        left = FSM(
            "s0",
            (
                tr("s0", "a", "1/2", 1),
                tr("s0", "b", "1/2", 1),
                tr("a", "t", 1, 1, 7),
                tr("b", "t", 1, 1, 7),
            ),
        )
        right = FSM("s0", (tr("s0", "t", 1, 2, 7),))
        result = compare_machines(left, right, window=2)
        self.assertTrue(result.equivalent)
        self.assertEqual(result.agreement_probability, Fraction(1))


class MarginalAndFormattingTests(unittest.TestCase):
    def test_prefix_marginal_folds_full_distribution(self):
        dist = {
            (SILENCE, Packet(10)): Fraction(1, 3),
            (SILENCE, Packet(20)): Fraction(1, 6),
            (Packet(10), SILENCE): Fraction(1, 2),
        }
        marginal = prefix_marginal(dist, 1)
        self.assertEqual(
            marginal,
            {
                (SILENCE,): Fraction(1, 2),
                (Packet(10),): Fraction(1, 2),
            },
        )
        full = prefix_marginal(dist, 2)
        self.assertEqual(full, dist)

    def test_prefix_marginal_rejects_negative_and_too_long(self):
        with self.assertRaises(ValueError):
            prefix_marginal({(SILENCE,): Fraction(1)}, -1)
        with self.assertRaises(ValueError):
            prefix_marginal({(SILENCE,): Fraction(1)}, 2)

    def test_format_helpers(self):
        self.assertEqual(format_symbol(SILENCE), "-")
        self.assertEqual(format_symbol(Packet(42)), "P(42)")
        self.assertEqual(
            format_word((SILENCE, Packet(42), SILENCE)),
            "- P(42) -",
        )

    def test_accept_protocol_matches_compare_machines(self):
        claimed = FSM("s0", (tr("s0", "t", 1, 1, 100),))
        actual = FSM("s0", (tr("s0", "u", 1, 1, 200),))
        via_accept = accept_protocol(claimed, actual, window=1)
        via_compare = compare_machines(claimed, actual, window=1)
        self.assertEqual(via_accept, via_compare)
        self.assertFalse(via_accept.equivalent)
        self.assertEqual(via_accept.window, 1)
        self.assertEqual(via_accept.emission, "end")


if __name__ == "__main__":
    unittest.main()
