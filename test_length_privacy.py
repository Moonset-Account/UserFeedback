"""length_privacy 的离线功能单测。

所有期望值均为手工推导的精确分数；本文件只使用标准库，不联网、不安装依赖。
运行方式（在本目录下）：

    python3 -I -m unittest -v test_length_privacy
"""

from __future__ import annotations

import unittest
from fractions import Fraction

from length_privacy import (
    END_MARKER,
    EndMarker,
    ComparisonReport,
    Configuration,
    Disagreement,
    Framing,
    all_posteriors,
    average_overhead,
    bayes_success_rate,
    compare_configs,
    expected_wire_length,
    frame_observation,
    observation_joint_masses,
    observation_likelihoods,
    observation_probabilities,
    optimal_guesses,
    path_contributions,
    posterior,
)

F = Fraction
FRAMING = Framing(payload_capacity=2, header_overhead=1)


def basic_config(name: str = "basic") -> Configuration:
    """两类别、两原长的基础配置（M=2, h=1）。"""
    return Configuration(
        name=name,
        priors={"A": F(1, 2), "B": F(1, 2)},
        length_distributions={
            "A": {1: 1},
            "B": {1: F(1, 2), 2: F(1, 2)},
        },
        padding_table={
            1: {0: F(1, 2), 1: F(1, 2)},
            2: {0: 1},
        },
        framing=FRAMING,
    )


class FrameObservationTests(unittest.TestCase):
    def test_empty_message_is_end_marker_only(self) -> None:
        self.assertEqual(frame_observation(0, 0, FRAMING), (END_MARKER,))

    def test_single_partial_frame(self) -> None:
        # 总载荷 1，帧线上长度 = h + 1 = 2
        self.assertEqual(frame_observation(1, 0, FRAMING), (2, END_MARKER))

    def test_exact_frame_boundary_keeps_end_marker(self) -> None:
        # 总载荷恰为 M 的整数倍：满帧后仍带结束标记
        self.assertEqual(frame_observation(2, 0, FRAMING), (3, END_MARKER))
        self.assertEqual(frame_observation(4, 0, FRAMING), (3, 3, END_MARKER))

    def test_partial_last_frame(self) -> None:
        self.assertEqual(frame_observation(3, 0, FRAMING), (3, 2, END_MARKER))

    def test_different_paths_share_observation(self) -> None:
        # 原长 1 + 填充 1 与原长 2 + 填充 0 的总载荷都是 2
        self.assertEqual(
            frame_observation(1, 1, FRAMING),
            frame_observation(2, 0, FRAMING),
        )

    def test_end_marker_is_singleton(self) -> None:
        self.assertIs(EndMarker(), END_MARKER)
        self.assertEqual(repr(END_MARKER), "END_MARKER")
        self.assertEqual(hash(END_MARKER), hash(EndMarker()))
        self.assertNotEqual(END_MARKER, 3)

    def test_rejects_negative_and_bad_type(self) -> None:
        with self.assertRaises(ValueError):
            frame_observation(-1, 0, FRAMING)
        with self.assertRaises(TypeError):
            frame_observation(1.0, 0, FRAMING)
        with self.assertRaises(ValueError):
            Framing(payload_capacity=0, header_overhead=1)
        with self.assertRaises(ValueError):
            Framing(payload_capacity=2, header_overhead=-1)


class BasicProbabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = basic_config()
        self.obs_short = (2, END_MARKER)   # 总载荷 1
        self.obs_full = (3, END_MARKER)    # 总载荷 2

    def test_likelihoods_merge_paths(self) -> None:
        likelihood = observation_likelihoods(self.config)
        # A: l=1，填充 0/1 各半
        self.assertEqual(likelihood[self.obs_short]["A"], F(1, 2))
        self.assertEqual(likelihood[self.obs_full]["A"], F(1, 2))
        # B: (l=1,p=0)=1/4 -> short；(l=1,p=1)=1/4 与 (l=2,p=0)=1/2
        # 两条路径合并 -> full 似然 3/4
        self.assertEqual(likelihood[self.obs_short]["B"], F(1, 4))
        self.assertEqual(likelihood[self.obs_full]["B"], F(3, 4))

    def test_path_contributions_list_merged_paths(self) -> None:
        contributions = path_contributions(self.config, self.obs_full, "B")
        self.assertEqual(
            sorted(contributions),
            sorted(((1, 1, F(1, 4)), (2, 0, F(1, 2)))),
        )
        merged = sum(mass for _, _, mass in contributions),
        self.assertEqual(merged[0], F(3, 4))

    def test_observation_probabilities_sum_to_one(self) -> None:
        probs = observation_probabilities(self.config)
        self.assertEqual(probs[self.obs_short], F(3, 8))
        self.assertEqual(probs[self.obs_full], F(5, 8))
        self.assertEqual(sum(probs.values(), F(0)), 1)

    def test_joint_masses_are_exact(self) -> None:
        joints = observation_joint_masses(self.config)
        self.assertEqual(joints[self.obs_short]["A"], F(1, 4))
        self.assertEqual(joints[self.obs_short]["B"], F(1, 8))
        self.assertEqual(joints[self.obs_full]["A"], F(1, 4))
        self.assertEqual(joints[self.obs_full]["B"], F(3, 8))

    def test_posteriors(self) -> None:
        post_short = posterior(self.config, self.obs_short)
        self.assertEqual(post_short["A"], F(2, 3))
        self.assertEqual(post_short["B"], F(1, 3))
        self.assertEqual(sum(post_short.values(), F(0)), 1)

        post_full = posterior(self.config, self.obs_full)
        self.assertEqual(post_full["A"], F(2, 5))
        self.assertEqual(post_full["B"], F(3, 5))

        all_post = all_posteriors(self.config)
        self.assertEqual(set(all_post), {self.obs_short, self.obs_full})

    def test_all_returned_probabilities_are_fractions(self) -> None:
        for per in observation_likelihoods(self.config).values():
            self.assertTrue(all(isinstance(v, Fraction) for v in per.values()))
        for per in all_posteriors(self.config).values():
            self.assertTrue(all(isinstance(v, Fraction) for v in per.values()))

    def test_bayes_success_rate(self) -> None:
        # 5/8 * 3/5 + 3/8 * 2/3 = 3/8 + 1/4 = 5/8
        self.assertEqual(bayes_success_rate(self.config), F(5, 8))
        guesses = optimal_guesses(self.config)
        self.assertEqual(guesses[self.obs_full].guess, "B")
        self.assertEqual(guesses[self.obs_short].guess, "A")

    def test_overhead_and_wire_length(self) -> None:
        # E[p] + h*E[n]：A=1/2+1=3/2，B=1/4+1=5/4，先验各半 -> 11/8
        self.assertEqual(average_overhead(self.config), F(11, 8))
        # E[l]=5/4，线上总长 = E[l] + 平均开销 = 21/8
        self.assertEqual(expected_wire_length(self.config), F(21, 8))

    def test_impossible_observation_rejected(self) -> None:
        with self.assertRaises(ValueError):
            posterior(self.config, (99, END_MARKER))
        with self.assertRaises(ValueError):
            posterior(self.config, (3,))  # 缺少结束标记
        with self.assertRaises(ValueError):
            path_contributions(self.config, (99, END_MARKER), "A")
        with self.assertRaises(ValueError):
            path_contributions(self.config, self.obs_full, "Z")


class MergeAcrossLengthsTests(unittest.TestCase):
    def test_same_class_paths_are_merged(self) -> None:
        config = Configuration(
            name="merge",
            priors={"A": 1},
            length_distributions={"A": {1: F(1, 2), 2: F(1, 2)}},
            padding_table={
                1: {0: F(1, 2), 1: F(1, 2)},
                2: {0: 1},
            },
            framing=FRAMING,
        )
        obs_full = (3, END_MARKER)
        # (l=1,p=1) 质量 1/4 与 (l=2,p=0) 质量 1/2 合并为 3/4
        self.assertEqual(observation_likelihoods(config)[obs_full]["A"], F(3, 4))
        self.assertEqual(
            sorted(path_contributions(config, obs_full, "A")),
            sorted(((1, 1, F(1, 4)), (2, 0, F(1, 2)))),
        )
        self.assertEqual(bayes_success_rate(config), 1)


class EmptyMessageTests(unittest.TestCase):
    def test_empty_observation_and_zero_length_padding(self) -> None:
        config = Configuration(
            name="empty",
            priors={"A": 1},
            length_distributions={"A": {0: 1}},
            padding_table={0: {0: F(1, 2), 2: F(1, 2)}},
            framing=Framing(payload_capacity=2, header_overhead=0),
        )
        probs = observation_probabilities(config)
        self.assertEqual(probs[(END_MARKER,)], F(1, 2))
        self.assertEqual(probs[(2, END_MARKER)], F(1, 2))
        self.assertEqual(posterior(config, (END_MARKER,))["A"], 1)
        self.assertEqual(average_overhead(config), F(1, 1))  # E[p]=1


class TieBreakingTests(unittest.TestCase):
    def test_deterministic_tie_break_records_all_tied(self) -> None:
        config = Configuration(
            name="tie",
            priors={"A": F(1, 2), "B": F(1, 2)},
            length_distributions={
                "A": {1: 1},
                "B": {1: 1},
            },
            padding_table={1: {0: 1}},
            framing=FRAMING,
        )
        guesses = optimal_guesses(config)
        decision = guesses[(2, END_MARKER)]
        self.assertEqual(decision.guess, "A")  # 声明顺序的第一个
        self.assertEqual(decision.tied_classes, ("A", "B"))
        self.assertEqual(bayes_success_rate(config), F(1, 2))


class ComparisonTests(unittest.TestCase):
    def _flip_configs(self) -> tuple[Configuration, Configuration]:
        # 等先验、无帧头、M=2。两配置平均开销都为 1/2，
        # 但在共同观察 (2, END) 上的最优猜测由 A 无平局地翻转为 B。
        framing = Framing(payload_capacity=2, header_overhead=0)
        common = dict(
            priors={"A": F(1, 2), "B": F(1, 2)},
            length_distributions={"A": {1: 1}, "B": {2: 1}},
            framing=framing,
        )
        config_x = Configuration(
            name="X",
            padding_table={
                1: {0: F(1, 3), 1: F(2, 3)},
                2: {0: F(2, 3), 1: F(1, 3)},
            },
            **common,
        )
        config_y = Configuration(
            name="Y",
            padding_table={
                1: {0: F(2, 3), 1: F(1, 3)},
                2: {0: F(7, 9), 3: F(2, 9)},
            },
            **common,
        )
        return config_x, config_y

    def test_equal_overhead_flip_report(self) -> None:
        config_x, config_y = self._flip_configs()
        # X: (2/3 + 1/3) / 2 = 1/2
        # Y: (1/3 + 3*2/9) / 2 = 1/2
        self.assertEqual(average_overhead(config_x), F(1, 2))
        self.assertEqual(average_overhead(config_y), F(1, 2))

        report = compare_configs(config_x, config_y)
        self.assertIsInstance(report, ComparisonReport)
        self.assertTrue(report.equal_overhead)
        self.assertEqual(report.success_rate_a, F(5, 6))
        self.assertEqual(report.success_rate_b, F(2, 3))

        self.assertEqual(len(report.disagreements), 1)
        disagreement = report.disagreements[0]
        self.assertIsInstance(disagreement, Disagreement)
        self.assertEqual(disagreement.observation, (2, END_MARKER))
        self.assertEqual(disagreement.guess_a, "A")
        self.assertEqual(disagreement.guess_b, "B")
        self.assertEqual(disagreement.tied_classes_a, ("A",))
        self.assertEqual(disagreement.tied_classes_b, ("B",))
        # X：A/B 联合质量 1/3 与 1/6，边缘 1/2；Y：1/6 与 7/18，边缘 5/9
        self.assertEqual(disagreement.observation_probability_a, F(1, 2))
        self.assertEqual(disagreement.observation_probability_b, F(5, 9))
        self.assertEqual(
            disagreement.posterior_a, {"A": F(2, 3), "B": F(1, 3)}
        )
        self.assertEqual(
            disagreement.posterior_b, {"A": F(3, 10), "B": F(7, 10)}
        )

        # X 独有：B 填充 1 -> 总载荷 3 -> (2,1,END)，联合概率 1/6
        self.assertEqual(
            report.only_in_a, (((2, 1, END_MARKER), F(1, 6)),)
        )
        # Y 独有：B 填充 3 -> 总载荷 5 -> (2,2,1,END)，联合概率 1/9
        self.assertEqual(
            report.only_in_b, (((2, 2, 1, END_MARKER), F(1, 9)),)
        )

    def test_unequal_overhead_raises_by_default(self) -> None:
        config_x, config_y = self._flip_configs()
        config_cheap = Configuration(
            name="cheap",
            priors=dict(config_x.priors),
            length_distributions={
                label: dict(row)
                for label, row in config_x.length_distributions.items()
            },
            padding_table={1: {0: 1}, 2: {0: 1}},
            framing=config_x.framing,
        )
        with self.assertRaises(ValueError):
            compare_configs(config_x, config_cheap)
        relaxed = compare_configs(
            config_x, config_cheap, check_equal_overhead=False
        )
        self.assertFalse(relaxed.equal_overhead)

    def test_incompatible_configs_rejected(self) -> None:
        config_x, config_y = self._flip_configs()
        other_labels = Configuration(
            name="other",
            priors={"A": F(1, 2), "C": F(1, 2)},
            length_distributions={"A": {1: 1}, "C": {2: 1}},
            padding_table={1: {0: 1}, 2: {0: 1}},
            framing=config_x.framing,
        )
        with self.assertRaises(ValueError):
            compare_configs(config_x, other_labels)

        other_framing = Configuration(
            name="other-frame",
            priors=dict(config_x.priors),
            length_distributions={
                label: dict(row)
                for label, row in config_x.length_distributions.items()
            },
            padding_table={
                length: dict(row)
                for length, row in config_x.padding_table.items()
            },
            framing=Framing(payload_capacity=3, header_overhead=0),
        )
        with self.assertRaises(ValueError):
            compare_configs(config_x, other_framing)


class ValidationTests(unittest.TestCase):
    def test_float_probability_rejected(self) -> None:
        with self.assertRaises(TypeError):
            Configuration(
                name="bad",
                priors={"A": 0.5},
                length_distributions={"A": {1: 1}},
                padding_table={1: {0: 1}},
                framing=FRAMING,
            )

    def test_prior_must_sum_to_one(self) -> None:
        with self.assertRaises(ValueError):
            Configuration(
                name="bad",
                priors={"A": F(1, 3), "B": F(1, 3)},
                length_distributions={"A": {1: 1}, "B": {1: 1}},
                padding_table={1: {0: 1}},
                framing=FRAMING,
            )

    def test_missing_padding_row(self) -> None:
        with self.assertRaises(ValueError):
            Configuration(
                name="bad",
                priors={"A": 1},
                length_distributions={"A": {3: 1}},
                padding_table={1: {0: 1}},
                framing=FRAMING,
            )

    def test_label_mismatch_between_priors_and_distributions(self) -> None:
        with self.assertRaises(ValueError):
            Configuration(
                name="bad",
                priors={"A": 1},
                length_distributions={"B": {1: 1}},
                padding_table={1: {0: 1}},
                framing=FRAMING,
            )

    def test_negative_padding_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Configuration(
                name="bad",
                priors={"A": 1},
                length_distributions={"A": {1: 1}},
                padding_table={1: {-1: 1}},
                framing=FRAMING,
            )


if __name__ == "__main__":
    unittest.main()
