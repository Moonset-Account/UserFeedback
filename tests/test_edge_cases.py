"""边界、交错顺序、输入校验与暴力枚举交叉验证。"""

import itertools
import unittest
from fractions import Fraction

from duty_acceptance import (
    Action,
    Observation,
    ProtocolSpec,
    Publication,
    Strategy,
    replay,
    solve,
)
JIA = "甲"
YI = "乙"
NIGHT = "夜班"
DAY = "白班"


def correlated_distribution():
    return {
        (0, 0): Fraction(3, 8),
        (0, 1): Fraction(1, 8),
        (1, 0): Fraction(1, 8),
        (1, 1): Fraction(3, 8),
    }


def night_table(transcript):
    jia_values = [pub.value for pub in transcript if pub.party == JIA]
    yi_values = [pub.value for pub in transcript if pub.party == YI]
    if sum(jia_values) == yi_values[0]:
        return NIGHT
    return DAY


def build_spec(rounds, distribution=None):
    return ProtocolSpec.create(
        joint_distribution=distribution or correlated_distribution(),
        parties=(JIA, YI),
        rounds=rounds,
        abstaining_party=JIA,
        replacement_value=0,
        shift_table=night_table,
        target_shift=NIGHT,
    )


class OneRoundTest(unittest.TestCase):
    def test_one_round_ji_first(self):
        # 单轮、甲先开：甲决定时看不到乙。
        # 甲=0（P=1/2）：公开 0，乙=0 才命中，条件 P(b=0)=3/4 -> 3/8。
        # 甲=1（P=1/2）：开启则 b=1 命中（条件 3/4），弃权公开 0
        # 则 b=0 命中（条件 1/4），故最大 3/8、最小 1/8。
        # 合计：最大 3/8+3/8=3/4，最小 3/8+1/8=1/2。
        spec = build_spec(((JIA, YI),))
        bounds = solve(spec)
        self.assertEqual(bounds.minimum_probability, Fraction(1, 2))
        self.assertEqual(bounds.maximum_probability, Fraction(3, 4))
        self.assertEqual(
            replay(spec, bounds.max_strategy).target_probability,
            Fraction(3, 4),
        )
        self.assertEqual(
            replay(spec, bounds.min_strategy).target_probability,
            Fraction(1, 2),
        )

    def test_one_round_yi_first_interleaving(self):
        # 交错：单轮乙先开、甲后开。甲能看到乙的值再决定。
        # 甲=0：公开值恒为 0，仅 b=0 命中（3/8），动作与结果无关。
        # 甲=1：最大策略针对 b 选择，全部命中（1/2）；最小策略对每个
        # 观察都选不命中动作（b=0 开启公开 1、b=1 弃权公开 0），贡献 0。
        # 合计：最大 3/8+1/2=7/8；最小 3/8。
        spec = build_spec(((YI, JIA),))
        bounds = solve(spec)
        self.assertEqual(bounds.maximum_probability, Fraction(7, 8))
        self.assertEqual(bounds.minimum_probability, Fraction(3, 8))
        max_replay = replay(spec, bounds.max_strategy)
        min_replay = replay(spec, bounds.min_strategy)
        self.assertEqual(max_replay.target_probability, Fraction(7, 8))
        self.assertEqual(min_replay.target_probability, Fraction(3, 8))
        # 甲的决策观察历史里必须有乙的公开。
        for obs in bounds.max_strategy.policy:
            self.assertEqual(len(obs.history), 1)
            self.assertEqual(obs.history[0].party, YI)

    def test_mixed_round_order_interleaving(self):
        # 两轮顺序交错：第一轮乙先甲后，第二轮甲先乙后。
        spec = build_spec(((YI, JIA), (JIA, YI)))
        bounds = solve(spec)
        # 甲=0：两轮公开恒为 0，仅 b=0 命中（3/8），动作与结果无关。
        # 甲=1：第一轮看到 b 后可自由规划两轮公开值，最大必命中（1/2）；
        # 最小可全程避开（贡献 0）。
        # 故最大 7/8、最小 3/8。
        self.assertEqual(bounds.maximum_probability, Fraction(7, 8))
        self.assertEqual(bounds.minimum_probability, Fraction(3, 8))
        self.assertEqual(
            replay(spec, bounds.max_strategy).target_probability,
            Fraction(7, 8),
        )
        self.assertEqual(
            replay(spec, bounds.min_strategy).target_probability,
            Fraction(3, 8),
        )


class BruteForceCrossCheckTest(unittest.TestCase):
    """对小规模实例枚举全部确定性策略，与 solve 的界交叉核对。"""

    @staticmethod
    def brute_force_bounds(spec):
        # 先用一次求解拿到根层全部可达观察历史（max/min 键集合相同）。
        probe = solve(spec)
        observations = tuple(probe.max_strategy.policy.keys())

        def brute_replay(policy):
            """显式模拟重放；未在枚举空间中的观察回退为 OPEN。"""
            hit = Fraction(0)
            for shares_tuple, prob in spec.joint_distribution.items():
                shares = dict(zip(spec.parties, shares_tuple))
                transcript = []
                for rnd in spec.rounds:
                    for party in rnd:
                        if party == spec.abstaining_party:
                            obs = Observation(
                                own_share=shares[spec.abstaining_party],
                                history=tuple(transcript),
                            )
                            action = policy.get(obs, Action.OPEN)
                            if action is Action.ABSTAIN:
                                pub = Publication(
                                    party, spec.replacement_value, True
                                )
                            else:
                                pub = Publication(
                                    party, shares[party], False
                                )
                        else:
                            pub = Publication(party, shares[party], False)
                        transcript.append(pub)
                if spec.shift_table(tuple(transcript)) == spec.target_shift:
                    hit += prob
            return hit

        best_max = Fraction(-1)
        best_min = Fraction(2)
        for bits in itertools.product((Action.OPEN, Action.ABSTAIN),
                                      repeat=len(observations)):
            policy = dict(zip(observations, bits))
            value = brute_replay(policy)
            best_max = max(best_max, value)
            best_min = min(best_min, value)
        return best_min, best_max

    def test_two_round_standard_order(self):
        spec = build_spec(((JIA, YI), (JIA, YI)))
        bounds = solve(spec)
        brute_min, brute_max = self.brute_force_bounds(spec)
        self.assertEqual(bounds.minimum_probability, brute_min)
        self.assertEqual(bounds.maximum_probability, brute_max)

    def test_two_round_reversed_order(self):
        spec = build_spec(((YI, JIA), (YI, JIA)))
        bounds = solve(spec)
        brute_min, brute_max = self.brute_force_bounds(spec)
        self.assertEqual(bounds.minimum_probability, brute_min)
        self.assertEqual(bounds.maximum_probability, brute_max)

    def test_one_round_with_independent_bits(self):
        uniform = {
            (0, 0): Fraction(1, 4),
            (0, 1): Fraction(1, 4),
            (1, 0): Fraction(1, 4),
            (1, 1): Fraction(1, 4),
        }
        spec = build_spec(((JIA, YI),), distribution=uniform)
        bounds = solve(spec)
        brute_min, brute_max = self.brute_force_bounds(spec)
        self.assertEqual(bounds.minimum_probability, brute_min)
        self.assertEqual(bounds.maximum_probability, brute_max)


class MultiPartyTest(unittest.TestCase):
    def test_three_party_one_round(self):
        parties = ("A", "B", "C")
        distribution = {
            bits: Fraction(1, 8) for bits in itertools.product((0, 1), repeat=3)
        }

        def table(transcript):
            values = {pub.party: pub.value for pub in transcript}
            return NIGHT if values["A"] + values["B"] == values["C"] else DAY

        spec = ProtocolSpec.create(
            joint_distribution=distribution,
            parties=parties,
            rounds=(("A", "B", "C"),),
            abstaining_party="A",
            replacement_value=0,
            shift_table=table,
            target_shift=NIGHT,
        )
        bounds = solve(spec)
        self.assertTrue(Fraction(0) <= bounds.minimum_probability <=
                        bounds.maximum_probability <= Fraction(1))
        result = replay(spec, bounds.max_strategy)
        self.assertEqual(result.target_probability, bounds.maximum_probability)
        # 所有轨迹概率和为 1。
        self.assertEqual(sum(r.probability for r in result.runs), Fraction(1))

    def test_four_party_two_rounds_smoke(self):
        parties = ("A", "B", "C", "D")
        distribution = {
            bits: Fraction(1, 16)
            for bits in itertools.product((0, 1), repeat=4)
        }

        def table(transcript):
            rounds = [transcript[i * 4:(i + 1) * 4] for i in range(2)]
            s0 = sum(p.value for p in rounds[0])
            s1 = sum(p.value for p in rounds[1])
            return NIGHT if s0 == s1 else DAY

        spec = ProtocolSpec.create(
            joint_distribution=distribution,
            parties=parties,
            rounds=(parties, tuple(reversed(parties))),
            abstaining_party="D",
            replacement_value=0,
            shift_table=table,
            target_shift=NIGHT,
        )
        bounds = solve(spec)
        self.assertTrue(Fraction(0) <= bounds.minimum_probability <=
                        bounds.maximum_probability <= Fraction(1))
        self.assertEqual(
            replay(spec, bounds.min_strategy).target_probability,
            bounds.minimum_probability,
        )

    def test_single_party_boundary(self):
        # 单方、单轮：公开值（或替代值 0）等于 0 即夜班。
        distribution = {(0,): Fraction(1, 2), (1,): Fraction(1, 2)}

        def table(transcript):
            return NIGHT if transcript[0].value == 0 else DAY

        spec = ProtocolSpec.create(
            joint_distribution=distribution,
            parties=("S",),
            rounds=(("S",),),
            abstaining_party="S",
            replacement_value=0,
            shift_table=table,
            target_shift=NIGHT,
        )
        bounds = solve(spec)
        # 最大：份额 1 也弃权公开 0 -> 全部命中 = 1。
        # 最小：份额 1 开启 -> 不命中，仅份额 0 命中 = 1/2。
        self.assertEqual(bounds.maximum_probability, Fraction(1))
        self.assertEqual(bounds.minimum_probability, Fraction(1, 2))


class ValidationTest(unittest.TestCase):
    def _kwargs(self, **overrides):
        kwargs = dict(
            joint_distribution=correlated_distribution(),
            parties=(JIA, YI),
            rounds=((JIA, YI), (JIA, YI)),
            abstaining_party=JIA,
            replacement_value=0,
            shift_table=night_table,
            target_shift=NIGHT,
        )
        kwargs.update(overrides)
        return kwargs

    def test_reject_five_parties(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(
                parties=("A", "B", "C", "D", "E"),
                joint_distribution={
                    bits: Fraction(1, 32)
                    for bits in itertools.product((0, 1), repeat=5)
                },
                rounds=(("A", "B", "C", "D", "E"),),
                abstaining_party="A",
            ))

    def test_reject_zero_or_three_rounds(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(rounds=()))
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(
                rounds=((JIA, YI),) * 3,
            ))

    def test_reject_round_not_permutation(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(rounds=((JIA, JIA),)))
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(rounds=((JIA,),)))

    def test_reject_unknown_abstaining_party(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(abstaining_party="丙"))

    def test_reject_bad_total_probability(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(
                joint_distribution={
                    (0, 0): Fraction(1, 2),
                    (1, 1): Fraction(1, 2),
                    (0, 1): Fraction(1, 2),
                    (1, 0): Fraction(0),
                }
            ))

    def test_reject_negative_probability(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(
                joint_distribution={
                    (0, 0): Fraction(2),
                    (1, 1): Fraction(-1),
                }
            ))

    def test_reject_float_probability(self):
        with self.assertRaises(TypeError):
            ProtocolSpec.create(**self._kwargs(
                joint_distribution={(0, 0): 0.5, (1, 1): 0.5}
            ))

    def test_reject_unhashable_share(self):
        with self.assertRaises(TypeError):
            ProtocolSpec.create(**self._kwargs(
                joint_distribution={
                    (["x"], 0): Fraction(1),
                },
                parties=(JIA, YI),
            ))

    def test_reject_wrong_tuple_length(self):
        with self.assertRaises(ValueError):
            ProtocolSpec.create(**self._kwargs(
                joint_distribution={(0,): Fraction(1)}
            ))

    def test_replay_missing_observation_raises(self):
        spec = build_spec(((JIA, YI), (JIA, YI)))
        empty_strategy = Strategy(name="empty", policy={})
        with self.assertRaises(KeyError):
            replay(spec, empty_strategy)


if __name__ == "__main__":
    unittest.main()
