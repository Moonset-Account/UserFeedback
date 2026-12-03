"""Local synthetic-data demonstration and self-check for the RSS calculator.

Run with::

    python3 -m rss_crosscount

It prints a concrete two-institution cross-count evaluation (including the
three reconstructed output shares), a repeated-delivery / interleaving
smoke walk-through, and the exact small-field enumeration verdict for the
single-node input-share distribution.  No network access or third-party
dependency is involved.
"""

from __future__ import annotations

from typing import Any, Dict

from .crosscount import cross_count, synthetic_flags
from .engine import RSSCalculator
from .sharing import check_distribution_independent


def run_demo() -> Dict[str, Any]:
    print("=" * 72)
    print("三方复制秘密分享 (3-party RSS) 标志位交叉计数演示")
    print("=" * 72)

    # 1) Normal synthetic scenario: 8 samples, field p=13 (> count bound).
    flags_a, flags_b = synthetic_flags(8, seed=20261204, mode="random")
    print(f"\n[1] 合成样本 n=8, 域 p=13")
    print(f"    机构 A 标志位: {flags_a}")
    print(f"    机构 B 标志位: {flags_b}")
    result = cross_count(flags_a, flags_b, p=13, circuit_id="demo-cross")
    print(f"    明文交叉计数(本地预言机): {result.cross_exact}")
    print(f"    三份输出份额 z0,z1,z2  : {result.shares}")
    print(f"    验收方重建总计 mod p   : {result.cross_residue}")
    print(
        f"    机构 A 总计 {result.total_a_exact} -> 重建 "
        f"{result.total_a_residue}; "
        f"机构 B 总计 {result.total_b_exact} -> 重建 {result.total_b_residue}"
    )
    assert result.cross_residue == result.cross_exact % 13
    assert result.total_a_residue == result.total_a_exact % 13
    assert result.total_b_residue == result.total_b_exact % 13

    # 2) Small-field wrap boundary: p=5, six overlapping samples -> 6 ≡ 1.
    a6, b6 = synthetic_flags(6, seed=1, mode="all")
    wrap = cross_count(a6, b6, p=5, circuit_id="demo-wrap")
    print(f"\n[2] 小域回绕边界: n=6 全相交, p=5")
    print(f"    明文交叉计数={wrap.cross_exact}, 域内重建={wrap.cross_residue} "
          f"(即 {wrap.cross_exact} mod 5)")
    assert wrap.cross_residue == 1

    # 3) Repeated delivery + interleaving of two logical circuits.
    print("\n[3] 按门编号重复投递 + 两条逻辑线路交错求值")
    engine = RSSCalculator(p=7, seed=7)
    c1 = engine.create_circuit("line-A")
    c2 = engine.create_circuit("line-B")
    x1 = engine.add_input(c1, "x", 3)
    y1 = engine.add_input(c1, "y", 4)
    x2 = engine.add_input(c2, "x", 2)
    y2 = engine.add_input(c2, "y", 5)
    r1 = engine.prepare_mul(c1, "gate-mul", x1, y1)
    r2 = engine.prepare_mul(c2, "gate-mul", x2, y2)  # same gate number, diff line
    engine.deliver_gate(c2, "gate-mul")               # deliver line B first
    engine.deliver_gate(c1, "gate-mul")               # then line A (interleaved)
    engine.redeliver_gate(c1, "gate-mul", times=1)    # repeat line A once
    engine.redeliver_gate(c2, "gate-mul", times=1)    # repeat line B once
    total1 = engine.accept(c1, "gate-mul")
    total2 = engine.accept(c2, "gate-mul")
    dup = sum(p.duplicate_count for p in engine.parties)
    print(f"    line-A: 3*4=12 mod7 -> 重建 {total1} (期望 5)")
    print(f"    line-B: 2*5=10 mod7 -> 重建 {total2} (期望 3)")
    print(f"    每线路 3 条消息各重投 1 次, 节点去重计数: {dup} (期望 6)")
    assert total1 == 12 % 7 and total2 == 10 % 7
    assert dup == 6

    # 4) Exact small-field enumeration of single-node share distributions.
    print("\n[4] 小域枚举: 单台持有的原始输入份额分布 vs 输入值")
    enum_report: Dict[str, Any] = {}
    for p in (2, 3, 5, 7):
        report = check_distribution_independent(p)
        enum_report[p] = report
        print(
            f"    p={p}: 枚举三元组 {report['triples_enumerated']} 个, "
            f"每节点 pair 数 {report['pairs_per_node']}, "
            f"均匀={report['uniform']}, 与输入值无关={report['independent_of_value']}"
        )
        assert report["ok"]

    print("\n演示全部断言通过。")
    return {
        "cross": {
            "flags_a": list(flags_a),
            "flags_b": list(flags_b),
            "cross_exact": result.cross_exact,
            "shares": result.shares,
            "cross_residue": result.cross_residue,
        },
        "wrap": {"exact": wrap.cross_exact, "residue": wrap.cross_residue},
        "interleave": {"line_a": total1, "line_b": total2, "duplicates": dup},
        "enumeration": {str(p): r for p, r in enum_report.items()},
    }


def main() -> None:
    run_demo()


if __name__ == "__main__":
    main()
