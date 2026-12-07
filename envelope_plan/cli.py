"""Command-line demo / smoke report for the envelope planner.

Run from the workspace root::

    python3 -m envelope_plan

The built-in synthetic instance is the budget trade-off from the README:
a cheap small envelope only fits the short length, while the expensive large
envelope fits everything. The optimum mixes the two envelopes so that both
classes present the same visible capacity distribution, beating the
"everyone uses the largest envelope" baseline.
"""

from __future__ import annotations

from fractions import Fraction

from . import Envelope, solve_integer


DEMO_DISTRIBUTIONS = {
    # Class A always contains the short archive.
    "A": {1: 1},
    # Class B mixes short and long archives equally.
    "B": {1: Fraction(1, 2), 3: Fraction(1, 2)},
}

DEMO_ENVELOPES = [
    Envelope(capacity=2, postage=1),   # fits length 1 only
    Envelope(capacity=4, postage=5),   # fits all lengths
]


def format_fraction(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}" if value.denominator != 1 else str(value.numerator)


def render_demo() -> str:
    plan = solve_integer(
        DEMO_DISTRIBUTIONS,
        DEMO_ENVELOPES,
        denominator=2,
    )
    report = plan.check()
    lines: list[str] = []
    lines.append("保密档案封套分配 —— 本地合成演示（精确整数份额）")
    lines.append("=" * 64)
    lines.append(f"分母 D = {plan.denominator}（每个真实长度把 D 份份额分给可装下的封套）")
    lines.append("封套目录（容量 = 收件人可见的封套总长度）：")
    for env in plan.envelopes:
        lines.append(f"  容量 {env.capacity:>2}  邮资 {format_fraction(env.postage):>4}")
    lines.append("")
    lines.append("各类档案的真实长度分布：")
    for cid in plan.class_ids:
        dist = ", ".join(
            f"长度 {length}: {format_fraction(weight)}"
            for length, weight in plan.weights[cid].items()
        )
        lines.append(f"  类别 {cid}: {dist}")
    lines.append("")
    lines.append("逐长度的整数份额分配（按封套容量顺序）：")
    for cid in plan.class_ids:
        for length, n_tuple in plan.shares[cid].items():
            prob = ", ".join(
                f"容量{env.capacity}={format_fraction(Fraction(n, plan.denominator))}"
                for env, n in zip(plan.envelopes, n_tuple)
            )
            lines.append(f"  类别 {cid} 真实长度 {length}: 份额 {list(n_tuple)}  ->  {prob}")
    lines.append("")
    lines.append("各类对外呈现的容量分布（必须完全一致，供复核）：")
    for cid in plan.class_ids:
        visible = ", ".join(
            f"容量 {cap}: {format_fraction(q)} ({float(q):.4f})"
            for cap, q in plan.visible[cid].items()
        )
        lines.append(f"  类别 {cid}: {visible}")
    lines.append("")
    baseline = plan.report()["baseline_all_largest_postage"]
    lines.append(
        f"最优期望邮资: {format_fraction(plan.expected_postage)} "
        f"= {plan.expected_postage_float:.4f}"
    )
    lines.append(f"全部改用最大封套的基线邮资: {baseline}")
    saving = plan.report()["saving_vs_all_largest"]
    lines.append(f"最优方案相对基线节省: {saving}")
    lines.append("")
    lines.append(
        "独立复核: " + ("全部约束通过 [OK]" if report.ok else "发现问题: " + "; ".join(report.errors))
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    _ = argv  # demo takes no arguments; kept for a stable entry point
    print(render_demo())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
