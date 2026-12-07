"""份额流向的基础场景测试（合成数据，纯本地离线）。"""

import unittest
from fractions import Fraction

from collective_attestation import (
    ABSTAIN,
    NO,
    UNDECIDED,
    YES,
    Ballot,
    CollectiveAttestation,
    Delegation,
)

F = Fraction


class FlowTestBase(unittest.TestCase):
    def _engine(self, members):
        engine = CollectiveAttestation()
        for member, weight in members.items():
            engine.add_member(member, weight)
        return engine

    def assertConserved(self, settlement):
        """四渠道之和必须恰好等于总权重，且均为非负 Fraction。"""
        self.assertIsInstance(settlement.yes, Fraction)
        channels = settlement.channels
        self.assertEqual(
            sum(channels.values(), Fraction(0)), settlement.total_weight
        )
        for value in channels.values():
            self.assertGreaterEqual(value, 0)


class DirectBallotTest(FlowTestBase):
    def test_direct_signers_absorb_arriving_shares(self):
        engine = self._engine({"a": 1, "b": 2, "c": 3})
        engine.cast_ballot(Ballot("t", "a", YES, 1))
        engine.cast_ballot(Ballot("t", "b", NO, 1))
        # c 不签字也不委托 -> 弃权
        s = engine.settle("t", 2)
        self.assertEqual(s.yes, 1)
        self.assertEqual(s.no, 2)
        self.assertEqual(s.abstain, 3)
        self.assertEqual(s.undecided, 0)
        self.assertConserved(s)

    def test_latest_ballot_wins_and_delegation_of_signer_is_disabled(self):
        engine = self._engine({"a": 1, "b": 1, "c": 1})
        engine.add_delegation(
            Delegation("t", "a", "c", F(1), effective_from=0)
        )
        engine.cast_ballot(Ballot("t", "a", YES, 1))
        engine.cast_ballot(Ballot("t", "a", NO, 3))  # 后投的反对覆盖赞成
        engine.cast_ballot(Ballot("t", "c", YES, 2))
        s = engine.settle("t", 4)
        # a 已签字：自己的出边失效，整票按反对吸收
        self.assertEqual(s.no, 1)
        self.assertEqual(s.yes, 1)  # 仅 c
        self.assertEqual(s.abstain, 1)  # b
        self.assertConserved(s)

    def test_ballot_cast_after_settlement_moment_is_not_effective(self):
        engine = self._engine({"a": 1})
        engine.cast_ballot(Ballot("t", "a", YES, 5))
        s = engine.settle("t", 4)
        self.assertEqual(s.yes, 0)
        self.assertEqual(s.abstain, 1)


class DelegationFlowTest(FlowTestBase):
    def test_partial_delegation_leftover_becomes_abstain(self):
        engine = self._engine({"a": F(1, 3), "b": 1})
        engine.add_delegation(
            Delegation("t", "a", "b", F(2, 5), effective_from=0)
        )
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        s = engine.settle("t", 2)
        # a: 2/5 转出 -> b 赞成；3/5 余量弃权。a 权重 1/3。
        # b 自身权重 1 被自己的赞成票吸收。
        self.assertEqual(s.yes, 1 + F(1, 3) * F(2, 5))
        self.assertEqual(s.abstain, F(1, 3) * F(3, 5))
        self.assertConserved(s)

    def test_delegation_chain(self):
        engine = self._engine({"a": 1, "b": 1, "c": 1})
        engine.add_delegation(Delegation("t", "a", "b", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "b", "c", 1, effective_from=0))
        engine.cast_ballot(Ballot("t", "c", NO, 1))
        s = engine.settle("t", 2)
        self.assertEqual(s.no, 3)
        self.assertEqual((s.abstain, s.undecided), (0, 0))
        self.assertConserved(s)

    def test_split_by_rational_weights(self):
        engine = self._engine({"a": F(1, 7), "b": 1, "c": 1})
        engine.add_delegation(
            Delegation("t", "a", "b", F(1, 3), effective_from=0)
        )
        engine.add_delegation(
            Delegation("t", "a", "c", F(1, 6), effective_from=0)
        )
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        engine.cast_ballot(Ballot("t", "c", NO, 1))
        s = engine.settle("t", 2)
        # b、c 自身权重分别被自己的赞成/反对票吸收。
        self.assertEqual(s.yes, 1 + F(1, 7) * F(1, 3))
        self.assertEqual(s.no, 1 + F(1, 7) * F(1, 6))
        # a 余量 1 - 1/3 - 1/6 = 1/2 弃权
        self.assertEqual(s.abstain, F(1, 7) * F(1, 2))
        self.assertConserved(s)

    def test_weighted_members_scale_distribution(self):
        engine = self._engine({"a": 4, "b": F(1, 2)})
        engine.add_delegation(Delegation("t", "a", "b", F(3, 4), effective_from=0))
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        s = engine.settle("t", 2)
        # a: 4 * 3/4 = 3 赞成，4 * 1/4 = 1 弃权；b: 1/2 赞成
        self.assertEqual(s.yes, F(7, 2))
        self.assertEqual(s.abstain, 1)
        self.assertConserved(s)


class RingTest(FlowTestBase):
    def test_ring_with_exit_geometric_series_exact(self):
        # a <-> b 各委托 1/2，a 另 1/2 出口给 c（赞成）
        engine = self._engine({"a": 1, "b": 1, "c": 1})
        engine.add_delegation(Delegation("t", "a", "b", F(1, 2), effective_from=0))
        engine.add_delegation(Delegation("t", "a", "c", F(1, 2), effective_from=0))
        engine.add_delegation(Delegation("t", "b", "a", F(1, 2), effective_from=0))
        engine.cast_ballot(Ballot("t", "c", YES, 1))
        s = engine.settle("t", 2)
        # 每轮：环内 a/b 各漏 1/2（a 漏给 c，b 漏给弃权）。
        # 几何级数：环内从 a、b 各 1 出发，每轮减半，
        #   流入 c 合计 1 * Σ(1/2)^k = 1，b 余量弃权合计 1；
        # 加上 c 自身赞成票吸收的 1：yes = 2，abstain = 1。
        self.assertEqual(s.yes, 2)
        self.assertEqual(s.abstain, 1)
        self.assertEqual(s.undecided, 0)
        self.assertConserved(s)

    def test_closed_ring_is_undecided(self):
        engine = self._engine({"a": 1, "b": 1, "c": 1})
        engine.add_delegation(Delegation("t", "a", "b", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "b", "c", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "c", "a", 1, effective_from=0))
        s = engine.settle("t", 2)
        self.assertEqual(s.undecided, 3)
        self.assertEqual((s.yes, s.no, s.abstain), (0, 0, 0))
        self.assertConserved(s)

    def test_ring_with_abstain_leak_drains_to_abstain(self):
        engine = self._engine({"a": 1, "b": 1})
        engine.add_delegation(Delegation("t", "a", "b", 1, effective_from=0))
        engine.add_delegation(
            Delegation("t", "b", "a", F(1, 2), effective_from=0)
        )  # b 余量 1/2 弃权 -> 环有泄漏
        s = engine.settle("t", 2)
        self.assertEqual(s.undecided, 0)
        self.assertEqual(s.abstain, 2)
        self.assertConserved(s)

    def test_ring_broken_by_internal_ballot(self):
        engine = self._engine({"a": 1, "b": 1, "c": 1})
        engine.add_delegation(Delegation("t", "a", "b", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "b", "c", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "c", "a", 1, effective_from=0))
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        s = engine.settle("t", 2)
        # 环被 b 的签字吸收点打破，全部份额最终赞成
        self.assertEqual(s.yes, 3)
        self.assertEqual(s.undecided, 0)
        self.assertConserved(s)

    def test_self_loop_closed_is_undecided(self):
        engine = self._engine({"a": 1})
        engine.add_delegation(Delegation("t", "a", "a", 1, effective_from=0))
        s = engine.settle("t", 2)
        self.assertEqual(s.undecided, 1)
        self.assertConserved(s)

    def test_self_loop_with_leak(self):
        engine = self._engine({"a": 1})
        engine.add_delegation(
            Delegation("t", "a", "a", F(1, 3), effective_from=0)
        )
        s = engine.settle("t", 2)
        self.assertEqual(s.undecided, 0)
        self.assertEqual(s.abstain, 1)
        self.assertConserved(s)


class SingleSettlementTest(FlowTestBase):
    def test_each_starting_member_weight_settled_once(self):
        # 汇聚结构：多个成员流向同一签字者，起始权重不得重复计算。
        engine = self._engine({"a": 1, "b": 2, "c": F(1, 2), "d": 5})
        engine.add_delegation(Delegation("t", "a", "d", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "b", "d", F(3, 4), effective_from=0))
        engine.add_delegation(Delegation("t", "c", "d", 1, effective_from=0))
        engine.cast_ballot(Ballot("t", "d", YES, 1))
        s = engine.settle("t", 2)
        expected_yes = 1 + 2 * F(3, 4) + F(1, 2) + 5
        self.assertEqual(s.yes, expected_yes)
        self.assertEqual(s.abstain, 2 * F(1, 4))
        self.assertConserved(s)
        # 总权重恒定
        self.assertEqual(s.total_weight, F(17, 2))


if __name__ == "__main__":
    unittest.main()
