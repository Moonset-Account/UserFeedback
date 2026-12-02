"""端到端示例：复现题面两个验收场景。

运行：python3 -I examples/acceptance_demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fractions import Fraction

from duty_acceptance import (
    Action,
    ProtocolSpec,
    replay,
    solve,
)

JIA = "甲"
YI = "乙"
NIGHT = "夜班"
DAY = "白班"


def night_table(transcript):
    """两轮甲公开数值之和等于乙的份额则夜班。"""
    jia = [pub.value for pub in transcript if pub.party == JIA]
    yi = [pub.value for pub in transcript if pub.party == YI]
    return NIGHT if sum(jia) == yi[0] else DAY


def make_spec(distribution):
    return ProtocolSpec.create(
        joint_distribution=distribution,
        parties=(JIA, YI),
        rounds=((JIA, YI), (JIA, YI)),
        abstaining_party=JIA,
        replacement_value=0,
        shift_table=night_table,
        target_shift=NIGHT,
    )


def main():
    correlated = {
        (0, 0): Fraction(3, 8),
        (0, 1): Fraction(1, 8),
        (1, 0): Fraction(1, 8),
        (1, 1): Fraction(3, 8),
    }
    independent = {bits: Fraction(1, 4) for bits in
                   ((0, 0), (0, 1), (1, 0), (1, 1))}

    print("== 场景一：相关分布 3/8, 1/8, 1/8, 3/8 ==")
    bounds = solve(make_spec(correlated))
    print("最大夜班概率:", bounds.maximum_probability)
    print("最小夜班概率:", bounds.minimum_probability)
    print("重放最大策略:", replay(make_spec(correlated),
                                  bounds.max_strategy).target_probability)
    print("重放最小策略:", replay(make_spec(correlated),
                                  bounds.min_strategy).target_probability)
    assert bounds.maximum_probability == Fraction(7, 8)
    assert bounds.minimum_probability == Fraction(3, 8)

    print("\n== 场景二：相互独立的公平比特，跨轮复用 ==")
    bounds2 = solve(make_spec(independent))
    print("最大夜班概率:", bounds2.maximum_probability)
    print("最小夜班概率:", bounds2.minimum_probability)
    assert bounds2.maximum_probability == Fraction(3, 4)
    assert bounds2.minimum_probability == Fraction(1, 4)

    print("\n== 策略可按观察历史重放（摘录最大策略） ==")
    for obs, action in list(bounds.max_strategy.policy.items())[:4]:
        hist = [(p.party, p.value, p.abstained) for p in obs.history]
        print(f"自身份额={obs.own_share} 历史={hist} -> {action.value}")

    print("\n全部断言通过。")
    # 显式引用，避免未使用告警时动作枚举被误删。
    assert Action.OPEN and Action.ABSTAIN


if __name__ == "__main__":
    main()
