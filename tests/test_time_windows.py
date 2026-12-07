"""按议题/签字时刻还原有效委托的时间窗口与交错场景测试。"""

import unittest
from datetime import datetime, timedelta
from fractions import Fraction

from collective_attestation import (
    NO,
    UNDECIDED,
    YES,
    Ballot,
    CollectiveAttestation,
    Delegation,
)

F = Fraction
T0 = datetime(2026, 1, 1, 9, 0, 0)


def t(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


class TimeWindowTest(unittest.TestCase):
    def _engine(self):
        engine = CollectiveAttestation()
        engine.add_member("a", 1)
        engine.add_member("b", 1)
        engine.add_member("c", 1)
        return engine

    def test_half_open_window_boundaries(self):
        engine = self._engine()
        # 窗口 [10, 20)
        engine.add_delegation(
            Delegation("t", "a", "b", 1, effective_from=t(10), effective_until=t(20))
        )
        engine.cast_ballot(Ballot("t", "b", YES, t(0)))

        before = engine.settle("t", t(9))
        self.assertEqual(before.yes, 1)          # b 自身被赞成票吸收
        self.assertEqual(before.abstain, 2)      # a 尚未委托，c 无安排

        at_start = engine.settle("t", t(10))
        self.assertEqual(at_start.yes, 2)        # 窗口起点含

        at_end = engine.settle("t", t(20))
        self.assertEqual(at_end.yes, 1)          # 窗口终点不含，委托失效
        self.assertEqual(at_end.abstain, 2)      # a、c 均无安排

    def test_open_ended_windows(self):
        engine = self._engine()
        engine.add_delegation(
            Delegation("t", "a", "b", 1, effective_from=t(5))
        )  # 无终点
        engine.add_delegation(
            Delegation("t", "b", "c", 1, effective_until=t(30))
        )  # 无起点
        engine.cast_ballot(Ballot("t", "c", NO, t(0)))
        self.assertEqual(engine.settle("t", t(5)).no, 3)
        self.assertEqual(engine.settle("t", t(30)).no, 1)   # b->c 已失效
        self.assertEqual(engine.settle("t", t(4)).no, 2)    # a->b 尚未生效

    def test_delegation_revoked_midway_changes_settlement(self):
        engine = self._engine()
        # a 先全权委托 b，后改委托 c；两段窗口不重叠
        engine.add_delegation(
            Delegation(
                "t", "a", "b", 1,
                effective_from=t(0), effective_until=t(10),
            )
        )
        engine.add_delegation(
            Delegation(
                "t", "a", "c", 1,
                effective_from=t(10), effective_until=t(20),
            )
        )
        engine.cast_ballot(Ballot("t", "b", YES, t(0)))
        engine.cast_ballot(Ballot("t", "c", NO, t(0)))
        early = engine.settle("t", t(9))
        late = engine.settle("t", t(15))
        self.assertEqual(early.yes, 2)   # a -> b 赞成，c 自己反对
        self.assertEqual(early.no, 1)
        self.assertEqual(late.no, 2)     # a -> c 反对，b 自己赞成
        self.assertEqual(late.yes, 1)

    def test_interleaved_ballot_and_delegation_timeline(self):
        # t=1 a 委托 b；t=3 b 投赞成（b 的出边自此失效）；
        # t=5 b 又登记委托 c（在其票之前已登记则直接失效，之后登记同样无效）；
        # t=8 a 改投反对票，a 的委托失效。
        engine = self._engine()
        engine.add_delegation(
            Delegation("t", "a", "b", 1, effective_from=t(1))
        )
        engine.add_delegation(
            Delegation("t", "b", "c", 1, effective_from=t(5))
        )
        engine.cast_ballot(Ballot("t", "b", YES, t(3)))
        engine.cast_ballot(Ballot("t", "a", NO, t(8)))
        engine.cast_ballot(Ballot("t", "c", NO, t(0)))

        at2 = engine.settle("t", t(2))
        # a->b 有效，b 尚未投票，b->c 未生效；b 的 1 全部经 c？否：
        # b 未投票，其出边 b->c 在 t=2 无效，故 b 权重 1 全部弃权；
        # a 的 1 抵达 b 后同样按 b 的有效边处理 -> 也弃权。
        self.assertEqual(at2.abstain, 2)
        self.assertEqual(at2.no, 1)  # c

        at6 = engine.settle("t", t(6))
        # b 已在 t=3 投票：b 吸收抵达份额，b->c 失效
        self.assertEqual(at6.yes, 2)  # a、b 均被 b 的赞成吸收
        self.assertEqual(at6.no, 1)   # c

        at9 = engine.settle("t", t(9))
        # a 在 t=8 投反对票：a 的委托失效，a 自己反对
        self.assertEqual(at9.no, 2)   # a、c
        self.assertEqual(at9.yes, 1)  # b

    def test_topics_are_isolated(self):
        engine = self._engine()
        engine.add_delegation(
            Delegation("t1", "a", "b", 1, effective_from=t(0))
        )
        engine.add_delegation(
            Delegation("t2", "a", "c", 1, effective_from=t(0))
        )
        engine.cast_ballot(Ballot("t1", "b", YES, t(0)))
        engine.cast_ballot(Ballot("t2", "c", NO, t(0)))
        s1 = engine.settle("t1", t(10))
        s2 = engine.settle("t2", t(10))
        self.assertEqual((s1.yes, s1.no), (2, 0))
        self.assertEqual((s2.yes, s2.no), (0, 2))
        # 未登记任何安排的议题：全部弃权
        s3 = engine.settle("t3", t(10))
        self.assertEqual(s3.abstain, 3)
        self.assertEqual(s3.undecided, 0)

    def test_closed_ring_then_exit_opens_later(self):
        # 同一图：t=10 前 a 全权给 b（封闭环），t=10 起改为半委托，
        # 余量成为弃权泄漏，环被打开，全部份额最终落入弃权。
        engine = self._engine()
        engine.add_delegation(
            Delegation(
                "t", "a", "b", 1,
                effective_from=t(0), effective_until=t(10),
            )
        )
        engine.add_delegation(
            Delegation(
                "t", "a", "b", F(1, 2), effective_from=t(10)
            )
        )
        engine.add_delegation(Delegation("t", "b", "c", 1, effective_from=t(0)))
        engine.add_delegation(Delegation("t", "c", "a", 1, effective_from=t(0)))

        early = engine.settle("t", t(9))
        self.assertEqual(early.undecided, 3)

        opened = engine.settle("t", t(15))
        self.assertEqual(opened.undecided, 0)
        self.assertEqual(opened.abstain, 3)
        self.assertEqual(opened.total_weight, 3)


class IntegerTimestampTest(unittest.TestCase):
    def test_integer_timestamps_work_same_way(self):
        engine = CollectiveAttestation()
        engine.add_member("a", 1)
        engine.add_member("b", 1)
        engine.add_delegation(
            Delegation(
                "t", "a", "b", F(1, 2),
                effective_from=2, effective_until=8,
            )
        )
        engine.cast_ballot(Ballot("t", "b", YES, 1))
        self.assertEqual(engine.settle("t", 5).yes, F(3, 2))
        self.assertEqual(engine.settle("t", 8).yes, 1)


if __name__ == "__main__":
    unittest.main()
