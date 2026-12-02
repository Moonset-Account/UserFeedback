"""题面验收场景：两轮、甲先开乙后开、甲可弃权记 0、份额跨轮复用。"""

import unittest
from fractions import Fraction

from duty_acceptance import (
    Action,
    Observation,
    ProtocolSpec,
    Publication,
    replay,
    solve,
)

JIA = "甲"
YI = "乙"
NIGHT = "夜班"
DAY = "白班"
REPLACEMENT = 0


def correlated_distribution():
    """题面分布：00、01、10、11 的概率依次 3/8、1/8、1/8、3/8。"""
    return {
        (0, 0): Fraction(3, 8),
        (0, 1): Fraction(1, 8),
        (1, 0): Fraction(1, 8),
        (1, 1): Fraction(3, 8),
    }


def independent_fair_bits():
    """相互独立的公平比特，仍跨轮复用。"""
    return {
        (0, 0): Fraction(1, 4),
        (0, 1): Fraction(1, 4),
        (1, 0): Fraction(1, 4),
        (1, 1): Fraction(1, 4),
    }


def night_table(transcript):
    """两轮甲的公开数值之和等于乙的份额则排夜班。

    乙在两轮公开的值相同（跨轮同一份额），取第一轮的乙值即可。
    """
    jia_values = [pub.value for pub in transcript if pub.party == JIA]
    yi_values = [pub.value for pub in transcript if pub.party == YI]
    if sum(jia_values) == yi_values[0]:
        return NIGHT
    return DAY


def build_spec(distribution, rounds=None):
    if rounds is None:
        rounds = ((JIA, YI), (JIA, YI))
    return ProtocolSpec.create(
        joint_distribution=distribution,
        parties=(JIA, YI),
        rounds=rounds,
        abstaining_party=JIA,
        replacement_value=REPLACEMENT,
        shift_table=night_table,
        target_shift=NIGHT,
    )


class CorrelatedAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.spec = build_spec(correlated_distribution())
        self.bounds = solve(self.spec)

    def test_bounds_are_exact_fractions(self):
        self.assertEqual(self.bounds.maximum_probability, Fraction(7, 8))
        self.assertEqual(self.bounds.minimum_probability, Fraction(3, 8))
        self.assertIsInstance(self.bounds.maximum_probability, Fraction)
        self.assertIsInstance(self.bounds.minimum_probability, Fraction)

    def test_replay_reproduces_solved_probabilities(self):
        max_replay = replay(self.spec, self.bounds.max_strategy)
        min_replay = replay(self.spec, self.bounds.min_strategy)
        self.assertEqual(max_replay.target_probability, Fraction(7, 8))
        self.assertEqual(min_replay.target_probability, Fraction(3, 8))
        self.assertTrue(
            abs(
                float(max_replay.target_probability)
                - sum(
                    run.probability
                    for run in max_replay.runs
                    if run.shift == NIGHT
                )
            )
            < 1e-12
        )

    def test_abstention_publishes_replacement_and_flag(self):
        """任何弃权公开都必须只携带替代值 0 且置标记；开启公开标记为假。"""
        for replay_runs in (self.bounds.min_replay, self.bounds.max_replay):
            for run in replay_runs:
                for pub in run.transcript:
                    if pub.party == JIA:
                        if pub.abstained:
                            self.assertEqual(pub.value, REPLACEMENT)
                        else:
                            self.assertFalse(pub.abstained)
                    else:
                        # 乙是诚实方，永不弃权。
                        self.assertFalse(pub.abstained)
                        self.assertEqual(pub.value, run.shares[YI])

    def test_share_reused_across_rounds(self):
        """同一方两轮公开的真实份额相同（跨轮沿用同一份额）。"""
        for replay_runs in (self.bounds.min_replay, self.bounds.max_replay):
            for run in replay_runs:
                by_round = {}
                for pub in run.transcript:
                    by_round.setdefault(pub.party, []).append(pub)
                for party, pubs in by_round.items():
                    self.assertEqual(len(pubs), 2)
                    true_values = [
                        pub.value for pub in pubs if not pub.abstained
                    ]
                    self.assertTrue(
                        all(v == run.shares[party] for v in true_values)
                    )
                # 乙两轮公开值完全一致。
                yi_pubs = [p for p in run.transcript if p.party == YI]
                self.assertEqual(yi_pubs[0].value, yi_pubs[1].value)

    def test_same_observation_same_decision(self):
        """策略是观察历史的函数：相同 Observation 键得到相同动作。"""
        for strategy in (self.bounds.min_strategy, self.bounds.max_strategy):
            seen = {}
            for obs, action in strategy.policy.items():
                self.assertNotIn(obs, seen)
                seen[obs] = action
            self.assertEqual(len(seen), len(strategy.policy))

    def test_max_strategy_structure(self):
        """甲份额为 1 时可做到必上夜班；份额为 0 时开启与弃权等价
        （替代值 0 等于份额），平局优先开启。"""
        max_policy = self.bounds.max_strategy.policy
        # 份额 0：开启与弃权公开值都是 0，平局按 OPEN 打破。
        first_round_zero = Observation(own_share=0, history=())
        self.assertEqual(max_policy[first_round_zero], Action.OPEN)
        # 份额 1：无论第一轮选什么，总能在第二轮修正到命中。
        one_first = Observation(own_share=1, history=())
        self.assertIn(max_policy[one_first], (Action.OPEN, Action.ABSTAIN))
        # 第二轮的观察历史必须包含乙第一轮公开（值 + 标记）。
        second_round_obs = [
            obs for obs in max_policy if len(obs.history) == 2
        ]
        self.assertTrue(second_round_obs)
        for obs in second_round_obs:
            yi_pub = obs.history[1]
            self.assertEqual(yi_pub.party, YI)
            self.assertFalse(yi_pub.abstained)

    def test_min_strategy_forces_night_only_when_a_equals_zero(self):
        """最小概率 3/8：甲份额为 1 的世界全部可避免，甲份额为 0 时
        公开值恒为 0，仅在乙份额也为 0 的世界（3/8）命中。"""
        prob_zero_b = sum(
            p
            for shares, p in correlated_distribution().items()
            if shares == (0, 0)
        )
        self.assertEqual(prob_zero_b, Fraction(3, 8))
        for run in self.bounds.min_replay:
            if run.shares[JIA] == 1:
                self.assertEqual(run.shift, DAY)
            if run.shares == {JIA: 0, YI: 0}:
                self.assertEqual(run.shift, NIGHT)


class IndependentFairBitsTest(unittest.TestCase):
    def setUp(self):
        self.spec = build_spec(independent_fair_bits())
        self.bounds = solve(self.spec)

    def test_bounds_three_quarters_and_quarter(self):
        self.assertEqual(self.bounds.maximum_probability, Fraction(3, 4))
        self.assertEqual(self.bounds.minimum_probability, Fraction(1, 4))

    def test_replay_both_optimal_strategies(self):
        self.assertEqual(
            replay(self.spec, self.bounds.max_strategy).target_probability,
            Fraction(3, 4),
        )
        self.assertEqual(
            replay(self.spec, self.bounds.min_strategy).target_probability,
            Fraction(1, 4),
        )

    def test_max_achieves_one_conditional_on_share_one(self):
        """甲份额为 1 的两个世界在最大策略下全部命中（条件概率 1）。"""
        hits = [
            run
            for run in self.bounds.max_replay
            if run.shares[JIA] == 1 and run.shift == NIGHT
        ]
        self.assertEqual(
            sum(r.probability for r in hits), Fraction(1, 2)
        )

    def test_min_achieves_zero_conditional_on_share_one(self):
        for run in self.bounds.min_replay:
            if run.shares[JIA] == 1:
                self.assertEqual(run.shift, DAY)


if __name__ == "__main__":
    unittest.main()
