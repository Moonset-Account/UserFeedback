"""报告渲染：Markdown（含可点击复核链接）、离线 HTML、JSON。"""

from __future__ import annotations

import html
import json
from typing import Any

from .matcher import ComparisonReport


def report_to_json(report: ComparisonReport, indent: int = 2, ensure_ascii: bool = False) -> str:
    return json.dumps(report.to_dict(), ensure_ascii=ensure_ascii, indent=indent)


def _loc_line(loc) -> str:
    return (
        f"第{loc.page}页·第{loc.column}栏·框`{loc.box}`"
        f"（块 `{loc.block_id}`）{loc.markdown_link('🔗 点击复核页号/框号')}"
    )


def _attribution_md(attr, level: int = 4, heading: str | None = None) -> list[str]:
    h = "#" * level
    if heading is None:
        heading = (
            f"声明 `{attr.declaration_id}` —— 归属确定"
            f"（{attr.supporting_solution_count} 个可行解释共同支持）"
        )
    lines = [
        f"{h} {heading}",
        "",
        f"- 主落点：{_loc_line(attr.primary)}",
        f"- 归属块序列（{len(attr.block_ids)} 块）："
        + " → ".join(f"`{bid}`" for bid in attr.block_ids),
    ]
    if len(attr.span) > 1:
        lines.append("- 全部定位框：")
        for loc in attr.span:
            lines.append(f"  - {_loc_line(loc)}")
    if attr.body_edge_ids:
        lines.append("- 依赖续接边：" + ", ".join(f"`{eid}`" for eid in attr.body_edge_ids))
    lines += [
        "",
        "> 逐字还原文本：",
        "",
        f"> {attr.reconstructed_text}",
        "",
        "复核核对项：",
    ]
    for item in attr.check_items:
        lines.append(f"  - {item}")
    lines.append("")
    return lines


def render_markdown(report: ComparisonReport) -> str:
    lines: list[str] = ["# 电子存证栏流与脚注归属比对报告", ""]
    lines.append(f"- 场景：{report.title or '(未命名)'}")
    verdict = "✅ 存在一套共同的栏流与脚注归属，可逐字还原全部签认声明" if report.feasible else "❌ 不存在满足全部约束的共同解释"
    lines.append(f"- 总体结论：**{verdict}**")
    lines.append(
        f"- 枚举到的可行解释数：{report.solution_count}"
        f"（枚举完整：{'是' if report.complete else '否'}"
        + ("，已触达上限被截断" if report.truncated else "")
        + "）"
    )
    lines.append(f"- 归属确定声明：{len(report.determined)} 项；存在分歧声明：{len(report.ambiguous)} 项")
    lines.append("")

    if report.warnings:
        lines.append("## ⚠️ 枚举警告")
        lines.append("")
        for w in report.warnings:
            lines.append(f"- {w}")
        lines.append("")

    if report.determined:
        lines.append("## 一、归属确定的声明")
        lines.append("")
        for attr in report.determined:
            lines.extend(_attribution_md(attr))

    if report.ambiguous:
        lines.append("## 二、归属存在分歧的声明（列出两种可核对的不同落点）")
        lines.append("")
        for amb in report.ambiguous:
            lines.append(
                f"### 声明 `{amb.declaration_id}`：在 {amb.distinct_attribution_count} 种归属、"
                f"{amb.distinct_landing_count} 个不同落点中未能唯一确定"
            )
            lines.append("")
            for alt in amb.alternatives:
                rank = amb.alternatives.index(alt) + 1
                lines.append(f"#### 候选落点 {rank}")
                lines.append("")
                lines.extend(
                    _attribution_md(
                        alt,
                        level=5,
                        heading=(
                            f"声明 `{amb.declaration_id}` 候选 {rank} 的归属证据"
                            f"（{alt.supporting_solution_count} 个可行解释支持）"
                        ),
                    )
                )
            lines.append("<details><summary>该声明的全部不同落点</summary>")
            lines.append("")
            for land in amb.all_landings:
                lines.append(
                    f"- 第{land['page']}页·第{land['column']}栏·框`{land['box']}`"
                    f"（块 `{land['block_id']}`，支持解释 {land['supporting_solution_count']} 个）"
                    f" {land['markdown_link']}"
                )
            lines.append("")
            lines.append("</details>")
            lines.append("")

    if report.diagnostics:
        lines.append("## 三、不可行诊断")
        lines.append("")
        for diag in report.diagnostics:
            lines.append(f"- {diag}")
        lines.append("")

    if not report.determined and not report.ambiguous and not report.diagnostics:
        lines.append("（无声明结果）")
        lines.append("")

    lines.append("---")
    lines.append(
        "复核链接使用 `notary-evidence://review?page=..&column=..&box=..&block=..` "
        "协议，可由电子存证复核端接管并跳转到对应页号与框号；JSON 结果中同时给出结构化页/栏/框字段。"
    )
    return "\n".join(lines)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def render_html(report: ComparisonReport) -> str:
    """生成自包含离线 HTML；每个落点是带 id 的锚点与可点击复核链接。"""
    parts: list[str] = [
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>电子存证比对报告</title>",
        "<style>",
        "body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;"
        "margin:0;background:#f5f6f8;color:#1f2329;line-height:1.7}",
        ".wrap{max-width:980px;margin:0 auto;padding:28px 20px 64px}",
        "h1{font-size:24px} h2{border-left:4px solid #2b6cb0;padding-left:10px;margin-top:34px}",
        "h3{margin-top:26px;color:#2b2f36} h4{margin:18px 0 6px;color:#444}",
        ".verdict{padding:14px 18px;border-radius:10px;font-size:16px;font-weight:600}",
        ".ok{background:#e6f6ec;color:#1d6f42;border:1px solid #9ad8b4}",
        ".bad{background:#fdecec;color:#9b2c2c;border:1px solid #f3b4b4}",
        ".card{background:#fff;border:1px solid #e3e6eb;border-radius:12px;padding:16px 20px;margin:14px 0;"
        "box-shadow:0 1px 2px rgba(0,0,0,.04)}",
        ".loc{display:inline-block;margin:2px 6px 2px 0;padding:2px 10px;border-radius:999px;"
        "background:#eaf2fd;color:#1d4e89;text-decoration:none;border:1px solid #c4d8f5;font-size:13px}",
        ".loc:hover{background:#d6e6fd}",
        "code{background:#f0f2f5;padding:1px 6px;border-radius:4px;font-size:13px}",
        ".quote{background:#fafafa;border-left:3px solid #c9d2e0;padding:8px 14px;margin:8px 0;"
        "white-space:pre-wrap;border-radius:0 8px 8px 0}",
        ".checks li{margin:3px 0}",
        ".alt{border-left:5px solid #d97706}",
        ".diag{background:#fff7ed;border:1px solid #fed7aa;border-radius:10px;padding:10px 16px;margin:8px 0}",
        "details{margin:8px 0} summary{cursor:pointer;color:#2b6cb0}",
        ".muted{color:#6b7280;font-size:13px}",
        "</style></head><body><div class='wrap'>",
        f"<h1>电子存证栏流与脚注归属比对报告</h1>",
        f"<p class='muted'>场景：{_esc(report.title or '(未命名)')}　"
        f"可行解释数：{report.solution_count}　枚举完整：{'是' if report.complete else '否'}</p>",
    ]
    if report.feasible:
        parts.append("<div class='verdict ok'>✅ 存在一套共同的栏流与脚注归属，可逐字还原全部签认声明</div>")
    else:
        parts.append("<div class='verdict bad'>❌ 不存在满足全部约束的共同解释</div>")

    for w in report.warnings:
        parts.append(f"<div class='diag'>⚠️ {_esc(w)}</div>")

    def loc_chip(loc) -> str:
        return (
            f"<a class='loc' id='loc-{_esc(loc.block_id)}' href='{_esc(loc.review_url)}' "
            f"title='复核链接：页 {loc.page} / 栏 {loc.column} / 框 {_esc(loc.box)}'>"
            f"第{loc.page}页·第{loc.column}栏·框{_esc(loc.box)}"
            f"（{_esc(loc.block_id)}）</a>"
        )

    def attr_card(attr, alt: bool = False) -> str:
        cls = "card alt" if alt else "card"
        out = [f"<div class='{cls}'>"]
        out.append(f"<h4>声明 <code>{_esc(attr.declaration_id)}</code> 的归属证据"
                   f"（{attr.supporting_solution_count} 个可行解释支持）</h4>")
        out.append("<p><b>主落点：</b>" + loc_chip(attr.primary) + "</p>")
        if len(attr.span) > 1:
            out.append("<p><b>全部定位框：</b>" + "".join(loc_chip(l) for l in attr.span) + "</p>")
        out.append("<p><b>块序列：</b>" + " → ".join(f"<code>{_esc(b)}</code>" for b in attr.block_ids) + "</p>")
        if attr.body_edge_ids:
            out.append("<p><b>续接边：</b>" + ", ".join(f"<code>{_esc(e)}</code>" for e in attr.body_edge_ids) + "</p>")
        out.append(f"<div class='quote'>{_esc(attr.reconstructed_text)}</div>")
        out.append("<ul class='checks'>")
        for item in attr.check_items:
            out.append(f"<li>{_esc(item)}</li>")
        out.append("</ul></div>")
        return "".join(out)

    if report.determined:
        parts.append("<h2>一、归属确定的声明</h2>")
        for attr in report.determined:
            parts.append(attr_card(attr))

    if report.ambiguous:
        parts.append("<h2>二、归属存在分歧的声明（两种可核对的不同落点）</h2>")
        for amb in report.ambiguous:
            parts.append(f"<div class='card'><h3>声明 <code>{_esc(amb.declaration_id)}</code>："
                         f"{amb.distinct_attribution_count} 种归属 / {amb.distinct_landing_count} 个不同落点</h3>")
            for i, alt in enumerate(amb.alternatives, 1):
                parts.append(f"<h4>候选落点 {i}</h4>")
                parts.append(attr_card(alt, alt=True))
            parts.append("<details><summary>全部不同落点（JSON 数据见同名 .json 报告）</summary><ul>")
            for land in amb.all_landings:
                parts.append(
                    f"<li>第{land['page']}页·第{land['column']}栏·框{_esc(land['box'])}"
                    f"（<code>{_esc(land['block_id'])}</code>，支持解释 {land['supporting_solution_count']}）"
                    f" <a class='loc' href='{_esc(land['review_url'])}'>复核链接</a></li>"
                )
            parts.append("</ul></details></div>")

    if report.diagnostics:
        parts.append("<h2>三、不可行诊断</h2>")
        for diag in report.diagnostics:
            parts.append(f"<div class='diag'>{_esc(diag)}</div>")

    parts.append(
        "<p class='muted'>所有页号/框号链接均携带结构化参数 "
        "<code>notary-evidence://review?page=..&amp;column=..&amp;box=..&amp;block=..</code>，"
        "供电子存证复核端跳转；本报告由 evidence_compare 离线生成，无网络访问。</p>"
    )
    parts.append("</div></body></html>")
    return "".join(parts)
