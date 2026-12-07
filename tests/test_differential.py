"""随机差分测试：用独立的逐跳质量流模拟交叉验证 SCC+消元主算法。

两种实现共享数据登记，但结算思路完全不同：

* 主算法：Tarjan 强连通分量 + 分量 DAG 逆序 + Fraction 高斯消元，给出
  精确有理数解；
* 参考实现：把每个起始成员的一单位质量当作独立令牌，逐跳按委托比例
  分裂、转发，一直迭代到环上残余质量小于 ``_EPS`` 为止。该实现是数值
  近似（截断无穷几何级数），因此与精确解按容差比较；封闭环上不衰减的
  残余质量则稳定保留并记为未决。

若封闭环判定或份额求解有偏差，两种算法会在大量随机图上出现分歧。
本测试只使用本地合成数据，不访问任何外部系统。
"""

import random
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
_EPS = F(1, 10) ** 12
_MAX_HOPS = 2000
_TOL = F(1, 10) ** 9


def simulate(members, edges, ballots):
    """逐跳质量流参考结算，返回四渠道 Fraction 合计（近似）。"""
    totals = {YES: F(0), NO: F(0), ABSTAIN: F(0), UNDECIDED: F(0)}
    adj = {u: list(es) for u, es in edges.items()}

    for start, weight in members.items():
        if weight == 0:
            continue
        # mass[u]：从该起始成员出发、当前停留在 u 的质量
        mass = {start: F(1)}
        for _ in range(_MAX_HOPS):
            active = sum(
                v for u, v in mass.items()
                if v > 0 and u not in ballots
            )
            if active <= _EPS:
                break
            nxt: dict[str, Fraction] = {}
            for u, amount in list(mass.items()):
                if amount == 0:
                    continue
                if u in ballots:
                    nxt[u] = nxt.get(u, F(0)) + amount  # 签字点吸收
                    continue
                outgoing = adj.get(u, ())
                forwarded = F(0)
                for v, w in outgoing:
                    piece = amount * w
                    forwarded += piece
                    nxt[v] = nxt.get(v, F(0)) + piece
                leak = amount - forwarded
                if leak > 0:
                    totals[ABSTAIN] += weight * leak
            mass = nxt
        # 结算最终停留：签字点入账，其余视为封闭环未决
        for u, amount in mass.items():
            if amount <= _EPS:
                continue
            if u in ballots:
                totals[ballots[u]] += weight * amount
            else:
                totals[UNDECIDED] += weight * amount
    return totals


class DifferentialRandomTest(unittest.TestCase):
    def assertCloseFraction(self, actual, expected, context):
        # 参考实现是截断近似，允许 _TOL 量级误差；主算法结果必须是精确 Fraction。
        self.assertIsInstance(actual, Fraction)
        gap = abs(actual - expected)
        self.assertLessEqual(
            gap,
            _TOL,
            msg=f"{context} 分歧过大：exact={actual} approx={expected} gap={gap}",
        )

    def test_random_graphs_match_mass_simulation(self):
        rng = random.Random(20261208)
        for trial in range(120):
            n = rng.randint(1, 7)
            members = [f"m{i}" for i in range(n)]
            engine = CollectiveAttestation()
            for u in members:
                engine.add_member(u, F(rng.randint(0, 5), rng.randint(1, 4)))

            for u in members:
                if rng.random() < 0.35:
                    decision = rng.choice((YES, NO))
                    cast_at = rng.randint(0, 5)
                    engine.cast_ballot(Ballot("t", u, decision, cast_at))
            at = rng.randint(0, 6)
            # 仅保留结算时刻已生效的最新票（与引擎口径一致）
            ballots = {
                u: b.decision
                for u, b in engine.effective_ballots("t", at).items()
            }

            # 每个非签字节点随机挑若干出边，用单位分数配权，保证和 <= 1
            for u in members:
                if u in ballots:
                    continue
                targets = rng.sample(members, rng.randint(0, min(n, 3)))
                if not targets:
                    continue
                weights = [F(1, rng.randint(2, 6)) for _ in targets]
                scale = sum(weights, F(0))
                if scale > 1:
                    weights = [w / scale for w in weights]
                for v, w in zip(targets, weights):
                    if w <= 0:
                        continue
                    engine.add_delegation(
                        Delegation(
                            "t", u, v, w,
                            effective_from=0, effective_until=10,
                        )
                    )

            # 参考实现直接复用引擎判定出的有效边与有效票，保证输入一致
            effective_edges = {u: [] for u in members}
            for d in engine.effective_delegations("t", at):
                if d.delegator in ballots:
                    continue
                effective_edges[d.delegator].append((d.delegatee, d.weight))

            settlement = engine.settle("t", at)
            expected = simulate(engine.members, effective_edges, ballots)
            for channel in (YES, NO, ABSTAIN, UNDECIDED):
                self.assertCloseFraction(
                    getattr(settlement, channel),
                    expected[channel],
                    f"trial={trial} channel={channel}",
                )
            # 守恒是精确硬性质，不允许容差
            self.assertEqual(
                settlement.yes + settlement.no
                + settlement.abstain + settlement.undecided,
                settlement.total_weight,
            )

    def test_closed_ring_undecided_is_stable_in_simulation(self):
        # 单独构造确定的封闭环，参考模拟中未决质量不应衰减
        members = {"a": F(2), "b": F(3)}
        edges = {
            "a": [("b", F(1))],
            "b": [("a", F(1))],
        }
        result = simulate(members, edges, {})
        self.assertEqual(result[UNDECIDED], 5)
        self.assertEqual(
            result[YES] + result[NO] + result[ABSTAIN], 0
        )


if __name__ == "__main__":
    unittest.main()
