"""输入校验、凭证签发与精确有理数边界测试。"""

import unittest
from fractions import Fraction

from collective_attestation import (
    NO,
    YES,
    Ballot,
    CollectiveAttestation,
    Credential,
    Delegation,
)

F = Fraction


class ValidationTest(unittest.TestCase):
    def test_member_weight_must_be_non_negative_rational(self):
        engine = CollectiveAttestation()
        engine.add_member("a", F(0))
        engine.add_member("b", "1/3")  # 字符串形式的有理数也可精确解析
        with self.assertRaises(ValueError):
            engine.add_member("c", -1)
        with self.assertRaises(ValueError):
            engine.add_member("d", "not-a-number")
        with self.assertRaises(ValueError):
            engine.add_member("", 1)

    def test_duplicate_member_rejected(self):
        engine = CollectiveAttestation()
        engine.add_member("a")
        with self.assertRaises(ValueError):
            engine.add_member("a")

    def test_delegation_weight_bounds(self):
        with self.assertRaises(ValueError):
            Delegation("t", "a", "b", 0)
        with self.assertRaises(ValueError):
            Delegation("t", "a", "b", F(3, 2))
        with self.assertRaises(ValueError):
            Delegation("t", "a", "b", -F(1, 2))
        d = Delegation("t", "a", "b", F(1, 2))
        self.assertEqual(d.weight, F(1, 2))

    def test_delegation_window_order(self):
        with self.assertRaises(ValueError):
            Delegation(
                "t", "a", "b", 1, effective_from=10, effective_until=10
            )
        with self.assertRaises(ValueError):
            Delegation(
                "t", "a", "b", 1, effective_from=11, effective_until=10
            )

    def test_unknown_members_rejected(self):
        engine = CollectiveAttestation()
        engine.add_member("a")
        with self.assertRaises(ValueError):
            engine.add_delegation(
                Delegation("t", "a", "ghost", 1, effective_from=0)
            )
        with self.assertRaises(ValueError):
            engine.cast_ballot(Ballot("t", "ghost", YES, 1))

    def test_ballot_decision_validation(self):
        with self.assertRaises(ValueError):
            Ballot("t", "a", "maybe", 1)

    def test_effective_outgoing_sum_exceeding_one_rejected_at_settlement(self):
        engine = CollectiveAttestation()
        engine.add_member("a")
        engine.add_member("b")
        engine.add_member("c")
        engine.add_delegation(
            Delegation(
                "t", "a", "b", F(2, 3),
                effective_from=0, effective_until=10,
            )
        )
        engine.add_delegation(
            Delegation("t", "a", "c", F(2, 3), effective_from=5)
        )
        # t=3 只有一条边，合法：a 转出 2/3 给 b，1/3 余量弃权；
        # 该引擎无人投票，b（自身 1 + 收到的 2/3）与 c（1）全部弃权。
        self.assertEqual(engine.settle("t", 3).abstain, 3)
        # t=7 两条边同时有效，和为 4/3 > 1
        with self.assertRaises(ValueError):
            engine.settle("t", 7)

    def test_duplicate_effective_edge_to_same_delegatee_rejected(self):
        engine = CollectiveAttestation()
        engine.add_member("a")
        engine.add_member("b")
        engine.add_delegation(
            Delegation(
                "t", "a", "b", F(1, 3),
                effective_from=0, effective_until=10,
            )
        )
        engine.add_delegation(
            Delegation(
                "t", "a", "b", F(1, 3),
                effective_from=5, effective_until=15,
            )
        )
        with self.assertRaises(ValueError):
            engine.settle("t", 7)

    def test_two_ballots_at_same_moment_rejected(self):
        engine = CollectiveAttestation()
        engine.add_member("a")
        engine.cast_ballot(Ballot("t", "a", YES, 5))
        engine.cast_ballot(Ballot("t", "a", NO, 5))
        with self.assertRaises(ValueError):
            engine.settle("t", 6)


class CredentialTest(unittest.TestCase):
    def _engine(self):
        engine = CollectiveAttestation()
        engine.add_member("a", 1)
        engine.add_member("b", 1)
        engine.add_member("c", 1)
        engine.add_member("d", 1)
        return engine

    def test_credential_issued_at_threshold_equality(self):
        engine = self._engine()
        engine.cast_ballot(Ballot("t", "a", YES, 1))
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        # 2/4 = 1/2，等号通过
        credential = engine.issue_credential("t", 2, threshold=F(1, 2))
        self.assertIsInstance(credential, Credential)
        self.assertEqual(credential.settlement.yes, 2)
        self.assertEqual(credential.credential_id, "cred-t-2")

    def test_credential_below_threshold_returns_none(self):
        engine = self._engine()
        engine.cast_ballot(Ballot("t", "a", YES, 1))
        self.assertIsNone(
            engine.issue_credential("t", 2, threshold=F(1, 2))
        )
        # 严格多数 3/5 场景：2/5 不通过
        engine.add_member("e", 1)
        self.assertIsNone(
            engine.issue_credential("t", 2, threshold=F(3, 5))
        )

    def test_quorum_undecided_does_not_count(self):
        engine = self._engine()
        # a,b,c 封闭环 -> 未决；d 赞成
        engine.add_delegation(Delegation("t", "a", "b", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "b", "c", 1, effective_from=0))
        engine.add_delegation(Delegation("t", "c", "a", 1, effective_from=0))
        engine.cast_ballot(Ballot("t", "d", YES, 1))
        # 赞成虽占 1/4，先看高 quorum：未决不算足票
        self.assertIsNone(
            engine.issue_credential(
                "t", 2, threshold=F(1, 5), quorum=F(1, 2)
            )
        )
        # quorum=1/4 时 d 的已决定份额恰好达标，且赞成 1 >= 1/5*4
        credential = engine.issue_credential(
            "t", 2, threshold=F(1, 5), quorum=F(1, 4)
        )
        self.assertIsNotNone(credential)
        self.assertEqual(credential.settlement.undecided, 3)

    def test_zero_total_weight_never_issues(self):
        engine = CollectiveAttestation()
        engine.add_member("a", 0)
        self.assertIsNone(engine.issue_credential("t", 1, threshold=0))

    def test_credential_against_opposition(self):
        engine = self._engine()
        engine.cast_ballot(Ballot("t", "a", YES, 1))
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        engine.cast_ballot(Ballot("t", "c", NO, 1))
        # d 弃权；赞成 2/4 不满足严格多数 >1/2 的 3/5 门槛
        self.assertIsNone(
            engine.issue_credential("t", 2, threshold=F(3, 5))
        )
        credential = engine.issue_credential("t", 2, threshold=F(1, 2))
        self.assertIsNotNone(credential)
        self.assertEqual(credential.settlement.no, 1)
        self.assertEqual(credential.settlement.abstain, 1)


class ExactArithmeticTest(unittest.TestCase):
    def test_no_floating_point_error_on_thirds(self):
        engine = CollectiveAttestation()
        engine.add_member("a", 1)
        engine.add_member("b", 1)
        engine.add_member("c", 1)
        # a 把 1/3 给 b，1/3 给 c，1/3 弃权
        engine.add_delegation(
            Delegation("t", "a", "b", F(1, 3), effective_from=0)
        )
        engine.add_delegation(
            Delegation("t", "a", "c", F(1, 3), effective_from=0)
        )
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        engine.cast_ballot(Ballot("t", "c", NO, 1))
        s = engine.settle("t", 2)
        self.assertEqual(s.yes, F(4, 3))
        self.assertEqual(s.no, F(4, 3))
        self.assertEqual(s.abstain, F(1, 3))
        self.assertEqual(s.as_strings()["yes"], "4/3")
        self.assertEqual(s.yes_share, F(4, 9))
        self.assertEqual(
            s.yes_share + s.no_share + s.abstain_share, Fraction(1)
        )

    def test_long_chain_exact_fractions(self):
        engine = CollectiveAttestation()
        n = 8
        for i in range(n):
            engine.add_member(f"m{i}", F(1, n))
        for i in range(n - 1):
            engine.add_delegation(
                Delegation("t", f"m{i}", f"m{i + 1}", F(i + 1, n),
                           effective_from=0)
            )
        engine.cast_ballot(Ballot("t", f"m{n - 1}", YES, 1))
        s = engine.settle("t", 2)
        # 全部为精确 Fraction，守恒成立，未决为 0（链无环）
        self.assertEqual(s.undecided, 0)
        self.assertEqual(
            s.yes + s.no + s.abstain, s.total_weight
        )
        self.assertEqual(s.total_weight, 1)
        # m7 自身权重赞成
        self.assertGreaterEqual(s.yes, F(1, n))


if __name__ == "__main__":
    unittest.main()
