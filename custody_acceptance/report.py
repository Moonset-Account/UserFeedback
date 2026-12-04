"""把 :class:`~custody_acceptance.audit.AcceptanceReport` 渲染成
面向保管员的中文文本报告。JSON 序列化请直接用 ``report.to_dict()``。
"""

from __future__ import annotations

from typing import Optional

from .audit import APPROVED_ONLY, SCHEME_ONLY, AcceptanceReport, Verdict
from .condition import describe_condition, parse_condition

__all__ = ["render_report"]

_DIRECTION_TEXT = {
    APPROVED_ONLY: "审批允许，但线性方案不能还原（授权宽于分片能力）",
    SCHEME_ONLY: "线性方案可以还原，但审批条件不允许（分片能力宽于授权）",
}


def _format_subset(subset: tuple) -> str:
    return "{" + ", ".join(subset) + "}"


def _render_coefficient_block(v: Verdict) -> list[str]:
    c = v.coefficients
    assert c is not None
    lines = [
        "    【组合系数】（系数按矩阵行对齐；Σ c_k·份额_k ≡ 秘密 mod "
        f"{c.prime}）",
    ]
    for label, coef in zip(c.labels, c.coefficients):
        lines.append(f"      {label}: c = {coef}")
    lines.append(f"    恒等式校验 cᵀM_R = {list(c.identity)}（应为 "
                 f"[1, 0, …, 0]，秩={c.rank}）")
    lines.append("    手算公式: " + c.expression())
    return lines


def _render_witness_block(v: Verdict, max_manual: int = 12) -> list[str]:
    w = v.witness
    assert w is not None
    lines = [
        f"    【不可还原见证】核向量 z = {list(w.relation)}"
        f"（坐标 {list(w.relation_names)}，首坐标归一化为 1）",
        f"    方向含义: 输入B − 输入A 的输入差为 z；对所见行 R 有 M_R·z ≡ 0 "
        f"(mod {w.prime})。",
        "    两组输入（秘密不同）:",
        f"      A: secret={w.input_a.secret}, randomness={list(w.input_a.randomness)}, "
        f"全部行份额={list(w.input_a.shares)}",
        f"      B: secret={w.input_b.secret}, randomness={list(w.input_b.randomness)}, "
        f"全部行份额={list(w.input_b.shares)}",
        f"    该集合所见行 {list(w.row_indices)} 的份额:",
        f"      A 所见 = {list(w.seen_shares_a)}",
        f"      B 所见 = {list(w.seen_shares_b)}",
        f"      完全相同: {'是' if w.seen_equal else '否（内部错误）'}",
        "    保管员手算复核（逐行代入）:",
    ]
    checks = list(w.manual_checks)
    for line in checks[:max_manual]:
        lines.append("      " + line)
    if len(checks) > max_manual:
        lines.append(f"      …（其余 {len(checks) - max_manual} 行见 JSON 报告）")
    return lines


def render_report(report: AcceptanceReport, *, max_detail: int = 8) -> str:
    """生成完整中文文本报告；差异明细默认只展开前 ``max_detail`` 个最少人数差异。"""
    cond_text = describe_condition(parse_condition(report.condition))
    out: list[str] = []
    out.append("=" * 72)
    out.append("保管室线性分片 · 审批条件验收报告")
    out.append("=" * 72)
    out.append(f"用例名称: {report.name}")
    out.append(f"素数 p = {report.prime}；随机列布局 = {report.random_layout}")
    out.append(f"参与方名单（{len(report.parties)} 方，上限 12）: "
               + ", ".join(report.parties))
    out.append(f"审批条件: {cond_text}")
    out.append("-" * 72)
    out.append(
        f"枚举参与者集合 {report.total_subsets} 个（2^{len(report.parties)}）；"
        f"方案可还原 {report.counts['reconstructable']} 个；"
        f"审批允许 {report.counts['approved']} 个。"
    )
    out.append(
        f"两边一致 {report.counts['matching']} 个；差异 {report.counts['discrepancies']} 个"
        f"（审批允许但不能还原 {report.counts[APPROVED_ONLY]}；"
        f"能还原但审批不允许 {report.counts[SCHEME_ONLY]}）。"
    )

    if report.matches:
        out.append("")
        out.append("结论: ✅ 线性方案可还原的集合与审批条件允许的集合恰好相等，")
        out.append("      未发现人数差异。")
        return "\n".join(out)

    out.append("")
    out.append(
        f"结论: ❌ 两个集合族不相等；人数最少的差异规模为 "
        f"{report.minimum_discrepancy_size} 人，"
        f"共 {len(report.minimum_discrepancies)} 个这样的集合："
    )
    out.append("-" * 72)

    shown = report.minimum_discrepancies[:max_detail]
    for idx, v in enumerate(shown, start=1):
        direction = _DIRECTION_TEXT[v.discrepancy_kind]  # type: ignore[index]
        out.append(
            f"[最少差异 {idx}/{len(report.minimum_discrepancies)}] "
            f"集合 {_format_subset(v.subset)}（{v.size} 人）"
        )
        out.append(f"    类型: {direction}")
        out.append(f"    涉及矩阵行: {list(v.row_indices)}")
        if v.coefficients is not None:
            out.extend(_render_coefficient_block(v))
        if v.witness is not None:
            out.extend(_render_witness_block(v))
        out.append("-" * 72)

    if len(report.minimum_discrepancies) > len(shown):
        out.append(
            f"（另有 {len(report.minimum_discrepancies) - len(shown)} 个同规模"
            "最少差异未展开；使用 --json 或 report.to_dict() 获取全部系数/见证。）"
        )
    out.append("")
    out.append("说明: 全部差异（含非最小规模）的逐条机器可读数据见 JSON 报告的")
    out.append('      "discrepancies" 字段；每个差异都附带系数或双输入见证。')
    return "\n".join(out)
