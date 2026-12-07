"""visible_distribution / build_segment 的合成数据单元测试。

全部输入为本地构造的合成 FSM，不接触任何真实设备或外部系统。
期望值均手工推导，概率用 fractions.Fraction 精确断言。
"""

from fractions import Fraction
import unittest

from acceptor import (
    FSM,
    Packet,
    SILENCE,
    Transition,
    build_segment,
    visible_distribution,
)


def tr(source, target, probability, duration, packet_length=None):
    return Transition(source, target, probability, duration, packet_length)


class SegmentTests(unittest.TestCase):
    def test_end_emission_packet_at_last_slot(self):
        segment = build_segment(tr("s", "t", 1, 3, 100), window=3, emission="end")
        self.assertEqual(segment, (SILENCE, SILENCE, Packet(100)))

    def test_start_emission_packet_at_first_slot(self):
        segment = build_segment(tr("s", "t", 1, 3, 100), window=3, emission="start")
        self.assertEqual(segment, (Packet(100), SILENCE, SILENCE))

    def test_silent_transition_is_all_silence(self):
        segment = build_segment(tr("s", "t", 1, 2), window=2)
        self.assertEqual(segment, (SILENCE, SILENCE))

    def test_truncation_end_hides_unfinished_packet(self):
        # d=3 的发包转移被 W=2 的观察窗截断：end 模式下包位于第 3 时隙，不可见
        segment = build_segment(tr("s", "t", 1, 3, 100), window=2, emission="end")
        self.assertEqual(segment, (SILENCE, SILENCE))

    def test_truncation_start_keeps_first_slot_packet(self):
        segment = build_segment(tr("s", "t", 1, 3, 100), window=2, emission="start")
        self.assertEqual(segment, (Packet(100), SILENCE))

    def test_zero_duration_packet_transition_contributes_nothing(self):
        segment = build_segment(tr("s", "t", 1, 0, 100), window=2)
        self.assertEqual(segment, ())


class DistributionTests(unittest.TestCase):
    def test_deterministic_single_packet_end_mode(self):
        fsm = FSM("s0", (tr("s0", "s1", 1, 2, 100),))
        dist = visible_distribution(fsm, window=2, emission="end")
        self.assertEqual(dist, {(SILENCE, Packet(100)): Fraction(1)})

    def test_deterministic_single_packet_start_mode(self):
        fsm = FSM("s0", (tr("s0", "s1", 1, 2, 100),))
        dist = visible_distribution(fsm, window=2, emission="start")
        self.assertEqual(dist, {(Packet(100), SILENCE): Fraction(1)})

    def test_terminal_state_fills_remaining_slots_with_silence(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 1),))  # t 为终止状态
        dist = visible_distribution(fsm, window=3)
        self.assertEqual(dist, {(SILENCE, SILENCE, SILENCE): Fraction(1)})

    def test_zero_duration_silent_transition_then_packet(self):
        fsm = FSM(
            "s0",
            (
                tr("s0", "s1", 1, 0),          # 0 时隙静默转移
                tr("s1", "t", 1, 1, 5),        # 紧接 1 时隙发包
            ),
        )
        dist = visible_distribution(fsm, window=1)
        self.assertEqual(dist, {(Packet(5),): Fraction(1)})

    def test_stochastic_distribution_exact_fractions_and_unit_mass(self):
        fsm = FSM(
            "s0",
            (
                tr("s0", "a", "1/3", 1, 10),
                tr("s0", "b", "1/2", 1, 20),
                tr("s0", "c", "1/6", 1),       # 静默分支
            ),
        )
        dist = visible_distribution(fsm, window=1)
        self.assertEqual(
            dist,
            {
                (Packet(10),): Fraction(1, 3),
                (Packet(20),): Fraction(1, 2),
                (SILENCE,): Fraction(1, 6),
            },
        )
        # 精确等于 1，不依赖浮点
        self.assertEqual(sum(dist.values(), Fraction(0)), Fraction(1))

    def test_internal_paths_merge_on_same_visible_word(self):
        # 菱形结构：两条等概率路径产生完全相同的可见词，必须合流为概率 1
        fsm = FSM(
            "s0",
            (
                tr("s0", "a", "1/2", 1),
                tr("s0", "b", "1/2", 1),
                tr("a", "t", 1, 1, 7),
                tr("b", "t", 1, 1, 7),
            ),
        )
        dist = visible_distribution(fsm, window=2)
        self.assertEqual(dist, {(SILENCE, Packet(7)): Fraction(1)})

    def test_merged_branches_with_distinct_words(self):
        fsm = FSM(
            "s0",
            (
                tr("s0", "a", "1/2", 1),
                tr("s0", "b", "1/2", 1),
                tr("a", "t", 1, 1, 7),
                tr("b", "t", 1, 1),       # 静默合流
            ),
        )
        dist = visible_distribution(fsm, window=2)
        self.assertEqual(
            dist,
            {
                (SILENCE, Packet(7)): Fraction(1, 2),
                (SILENCE, SILENCE): Fraction(1, 2),
            },
        )

    def test_longer_window_with_self_loop_transitions(self):
        # s0 以 1/2 发包后回到自身、1/2 静默进入终止态
        fsm = FSM(
            "s0",
            (
                tr("s0", "s0", "1/2", 1, 9),
                tr("s0", "t", "1/2", 1),
            ),
        )
        dist = visible_distribution(fsm, window=2)
        expected = {
            (Packet(9), Packet(9)): Fraction(1, 4),
            (Packet(9), SILENCE): Fraction(1, 4),
            (SILENCE, SILENCE): Fraction(1, 2),  # 终止后剩余时隙补静默
        }
        self.assertEqual(dist, expected)
        self.assertEqual(sum(dist.values(), Fraction(0)), Fraction(1))

    def test_unfinished_transmission_truncated_end_mode(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 3, 100),))
        dist = visible_distribution(fsm, window=2, emission="end")
        # 窗结束时传输未完成：只算已发生的两个静默时隙，包不计入
        self.assertEqual(dist, {(SILENCE, SILENCE): Fraction(1)})

    def test_unfinished_transmission_truncated_start_mode(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 3, 100),))
        dist = visible_distribution(fsm, window=2, emission="start")
        self.assertEqual(dist, {(Packet(100), SILENCE): Fraction(1)})

    def test_zero_window_is_empty_word(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 1, 100),))
        self.assertEqual(visible_distribution(fsm, window=0), {(): Fraction(1)})


class ValidationTests(unittest.TestCase):
    def test_float_probability_rejected(self):
        with self.assertRaises(TypeError):
            Transition("s0", "t", 0.5, 1)

    def test_non_positive_probability_rejected(self):
        with self.assertRaises(ValueError):
            Transition("s0", "t", 0, 1)

    def test_negative_duration_rejected(self):
        with self.assertRaises(ValueError):
            Transition("s0", "t", 1, -1)

    def test_boolean_duration_rejected(self):
        with self.assertRaises(TypeError):
            Transition("s0", "t", 1, True)

    def test_outgoing_probabilities_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            FSM("s0", (tr("s0", "a", "1/3", 1), tr("s0", "b", "1/3", 1)))

    def test_undeclared_state_rejected(self):
        with self.assertRaises(ValueError):
            FSM(
                "s0",
                (tr("s0", "s1", 1, 1),),
                states=frozenset({"s0"}),
            )

    def test_zero_duration_cycle_rejected(self):
        with self.assertRaises(ValueError):
            FSM(
                "s0",
                (
                    tr("s0", "s1", 1, 0),
                    tr("s1", "s0", 1, 0),
                ),
            )

    def test_bad_emission_mode_rejected(self):
        fsm = FSM("s0", (tr("s0", "t", 1, 1),))
        with self.assertRaises(ValueError):
            visible_distribution(fsm, window=1, emission="middle")  # type: ignore[arg-type]

    def test_rational_string_probabilities_are_exact(self):
        edge = Transition("s0", "t", "2/7", 1)
        self.assertEqual(edge.probability, Fraction(2, 7))
        self.assertIsInstance(edge.probability, Fraction)


if __name__ == "__main__":
    unittest.main()
