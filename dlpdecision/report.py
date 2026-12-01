"""决策结果的结构化序列化与中文文本报告。"""

from __future__ import annotations

import json
from typing import Any

from .solver import DecisionResult


def result_to_dict(result: DecisionResult) -> dict[str, Any]:
    optimal = result.optimal
    out = None
    if optimal is not None and optimal.outbound is not None:
        out = {
            "tree_uids": sorted(optimal.outbound.tree.all_uids()),
            "levels": {uid: level.value for uid, level in optimal.outbound.levels.items()},
            "notices": optimal.outbound.notices,
        }
    return {
        "feasible": result.feasible,
        "message_id": result.analysis.request.message_id,
        "ceiling": result.ceiling.value,
        "ceiling_chinese": result.ceiling.chinese,
        "binding_recipient": result.analysis.binding_recipient,
        "required_group_uid": result.required_group_uid,
        "total_cost": optimal.cost if optimal else None,
        "selected_action_ids": list(optimal.action_ids) if optimal else [],
        "quarantine_decisions": [d.to_dict() for d in result.quarantine_decisions],
        "adoption_decisions": [d.to_dict() for d in result.adoption_decisions],
        "signed_replacements": [d.to_dict() for d in result.signed_replacements],
        "reference_locations": [r.to_dict() for r in result.analysis.references.locations],
        "violations": [v.to_dict() for v in result.analysis.violations],
        "client_exposure": {
            name: sorted(uids) for name, uids in result.analysis.exposure.items()
        },
        "client_readability": (
            {
                name: {
                    "readable": rr.readable,
                    "selected_uid": rr.selected_uid,
                    "reason": rr.reason,
                }
                for name, rr in optimal.verification.readability.items()
            }
            if optimal and optimal.verification
            else {}
        ),
        "ranked_plans": [
            {
                "cost": p.cost,
                "action_ids": list(p.action_ids),
                "kinds": list(p.kinds),
                "n_quarantine": p.n_quarantine,
                "n_adopt": p.n_adopt,
                "n_replace_signed": p.n_replace_signed,
            }
            for p in result.ranked_plans
        ],
        "blocking_reasons": result.blocking_reasons,
        "catalog_problems": result.catalog.problems,
        "stats": result.stats,
        "outbound": out,
    }


def result_to_json(result: DecisionResult, indent: int = 2, ensure_ascii: bool = False) -> str:
    return json.dumps(result_to_dict(result), indent=indent, ensure_ascii=ensure_ascii)


def _line(char: str = "=", n: int = 72) -> str:
    return char * n


def render_text(result: DecisionResult) -> str:
    d = result_to_dict(result)
    lines: list[str] = []
    lines.append(_line("="))
    lines.append("邮件出站 DLP 离线决策报告")
    if d["message_id"]:
        lines.append(f"邮件标识: {d['message_id']}")
    lines.append(_line("="))
    lines.append(
        f"收件方最严许可: {d['ceiling_chinese']}（{d['ceiling']}）"
        + (f"；约束来源: {d['binding_recipient']}" if d["binding_recipient"] else "")
    )
    lines.append(
        f"发现违规部分 {len(d['violations'])} 个；引用位置 {len(d['reference_locations'])} 条；"
        f"候选动作 {result.stats.get('catalog_actions', 0)} 个；"
        f"可行方案 {result.stats.get('feasible_plans', 0)} 个。"
    )

    lines.append("")
    lines.append(_line("-"))
    lines.append("一、内联引用位置（按所属容器解析）")
    lines.append(_line("-"))
    if not d["reference_locations"]:
        lines.append("（未发现 cid / Content-Location 引用）")
    for ref in d["reference_locations"]:
        if ref["resolved"]:
            lines.append(
                f"  [{ref['scope_path']}] 容器 {ref['scope_uid']} <- 引用者 "
                f"{ref['referrer_path']} ({ref['referrer_uid']})\n"
                f"      {ref['token']}  ->  目标 {ref['target_path']} "
                f"({ref['target_uid']}) 密级={ref['target_level']} "
                f"出现 {ref['occurrences']} 次"
            )
        else:
            lines.append(
                f"  [{ref['scope_path']}] 容器 {ref['scope_uid']} <- 引用者 "
                f"{ref['referrer_path']} ({ref['referrer_uid']})\n"
                f"      {ref['token']}  ->  所属容器内未解析（不跨容器查找）"
            )

    lines.append("")
    lines.append(_line("-"))
    lines.append("二、分级违规")
    lines.append(_line("-"))
    if not d["violations"]:
        lines.append("（无违规：所有部分均在收件方许可之内）")
    for v in d["violations"]:
        clients = "、".join(v["exposed_by"]) if v["exposed_by"] else "（无客户端暴露记录）"
        lines.append(
            f"  - {v['path']} {v['uid']} [{v['media_type']}] "
            f"密级 {v['level_chinese']}（上限 {v['ceiling']}）"
            + (f" 文件名={v['part_name']}" if v["part_name"] else "")
            + (f" 标签={','.join(v['tags'])}" if v["tags"] else "")
        )
        lines.append(f"      暴露客户端: {clients}")
        if v["signed_unit_id"]:
            lines.append(f"      属于签名覆盖组: {v['signed_unit_id']}（只能整体替换）")
        for ref in v["reference_locations"]:
            lines.append(
                f"      被引用位置: {ref['referrer_path']}({ref['referrer_uid']}) "
                f"中的 {ref['token']}，所在容器路径 {ref['scope_path']}"
            )

    lines.append("")
    lines.append(_line("-"))
    lines.append("三、最优合规外发结构")
    lines.append(_line("-"))
    if not result.feasible:
        lines.append("结论: 不存在满足全部约束的合规外发结构。")
        for reason in result.blocking_reasons:
            lines.append(f"  阻塞原因: {reason}")
        return "\n".join(lines)

    opt = result.optimal
    assert opt is not None
    lines.append(f"结论: 存在合规结构，最低总费用 = {opt.cost:.3f}（费用单位为抽象成本）")
    lines.append("选中动作（按应用顺序无关，目标互不重叠）:")
    for a in opt.actions:
        lines.append(f"  * [{a.kind.value}] {a.id}  cost={a.cost:.3f}")
        lines.append(f"      {a.reason}")

    lines.append("")
    lines.append("3.1 隔离决定（含内容标签与引用位置）")
    if not result.quarantine_decisions:
        lines.append("  （无隔离动作）")
    for q in result.quarantine_decisions:
        class_label = {
            "nested-message": "嵌套邮件附件整封隔离",
            "attachment": "附件隔离",
            "inline-resource": "内联资源隔离",
            "body-part": "正文部分隔离",
            "other": "部分隔离",
        }.get(q.part_class, "部分隔离")
        lines.append(
            f"  ● [{class_label}] {q.target_path} ({q.target_uid}) "
            f"[{q.media_type}] 密级={q.level.chinese}({q.level.value})"
            + (f" 文件名={q.part_name}" if q.part_name else "")
        )
        if q.tags:
            lines.append(f"      关联内容标签: {', '.join(q.tags)}")
        lines.append(f"      决定依据: {q.reason}")
        if q.affected_clients:
            lines.append(f"      受影响客户端: {', '.join(q.affected_clients)}")
        if q.reference_locations:
            for ref in q.reference_locations:
                lines.append(
                    f"      引用位置: 容器 {ref.scope_path} 内 "
                    f"{ref.referrer_path}({ref.referrer_uid}) 的 {ref.token} "
                    f"指向本部分（解析目标 {ref.target_path}）"
                )
        else:
            lines.append("      引用位置: 无（未被内联引用，作为附件/独立资源隔离）")

    lines.append("")
    lines.append("3.2 已批准等价正文采用")
    if not result.adoption_decisions:
        lines.append("  （无正文采用动作）")
    for ad in result.adoption_decisions:
        lines.append(
            f"  ● 槽位 {ad.target_path} ({ad.target_uid}) <- 批准载体 "
            f"{ad.carrier_uid} [{ad.carrier_media_type}] "
            f"密级={ad.carrier_level.value} cost={ad.cost:.3f}"
            + (f" 候选={ad.candidate_id}" if ad.candidate_id else "（树内已批准正文）")
        )
        lines.append(f"      {ad.reason}")
        lines.append(
            f"      可读客户端: {', '.join(ad.readable_by) if ad.readable_by else '无'}"
            + (
                f"；不可读: {', '.join(ad.not_readable_by)}"
                if ad.not_readable_by
                else ""
            )
        )

    lines.append("")
    lines.append("3.3 签名覆盖组整体替换")
    if not result.signed_replacements:
        lines.append("  （无签名组替换动作）")
    for sr in result.signed_replacements:
        lines.append(
            f"  ● {sr.unit_id}: 信封 {sr.envelope_path} ({sr.envelope_uid}) "
            f"-> 公共副本 {sr.copy_id} ({sr.carrier_uid}) cost={sr.cost:.3f}"
        )
        lines.append(f"      {sr.reason}")
        if sr.affected_clients:
            lines.append(f"      受影响客户端: {', '.join(sr.affected_clients)}")

    lines.append("")
    lines.append(_line("-"))
    lines.append("四、逐客户端必需正文可读性复核")
    lines.append(_line("-"))
    for name, rr in d["client_readability"].items():
        mark = "可读 ✓" if rr["readable"] else "不可读 ✗"
        lines.append(f"  - {name}: {mark}（渲染节点 {rr['selected_uid']}）")
        lines.append(f"      {rr['reason']}")

    lines.append("")
    lines.append(_line("-"))
    lines.append("五、费用最优性（全部可行方案，按费用升序）")
    lines.append(_line("-"))
    for i, p in enumerate(d["ranked_plans"][:10], start=1):
        lines.append(
            f"  {i}. cost={p['cost']:.3f} actions={list(p['action_ids'])}"
        )
    if len(d["ranked_plans"]) > 10:
        lines.append(f"  … 其余 {len(d['ranked_plans']) - 10} 个可行方案见 to_dict()")

    lines.append("")
    lines.append(_line("="))
    lines.append("报告结束")
    return "\n".join(lines)
