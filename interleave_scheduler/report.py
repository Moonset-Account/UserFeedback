"""把求解结果渲染成题面要求的中文打印报告。

``render_report(result)`` 返回字符串；``print_report(result)`` 直接输出到
标准输出。报告包含：

1. 最优最短日程（每个符号的码字编号、码字内序号、时隙、线路，以及完成时隙）；
2. 逐码字的最坏擦除数、修复容量与是否可恢复；
3. 每个最坏值对应的窗口组，以及组内实际覆盖该码字符号的窗口明细和被擦符号。
"""

from __future__ import annotations

import sys
from typing import TextIO

from .model import SolveResult


def _window_text(result: SolveResult, window_id: str) -> str:
    window = result.problem.window_by_id.get(window_id)
    if window is None:
        return window_id
    return (
        f"{window.id}@线路{window.line}"
        f"[时隙{window.start}..{window.end}]"
    )


def render_report(result: SolveResult) -> str:
    """渲染完整中文报告字符串。"""

    lines: list[str] = []
    problem = result.problem

    lines.append("=" * 72)
    lines.append("交织排程结果")
    lines.append("=" * 72)

    cw_desc = "；".join(
        f"码字{c.id}: {c.symbols}符号/截止时隙{c.deadline}/可修复{c.max_erasures}擦除"
        for c in problem.codewords
    )
    lines.append(f"码字参数: {cw_desc}")
    lines.append(
        f"时隙可用线路: "
        + "；".join(
            f"t={slot}:[{','.join(lines_)}]"
            for slot, lines_ in sorted(problem.availability.items())
        )
    )
    lines.append(
        f"擦除窗口 {len(problem.windows)} 段，窗口组 {len(problem.groups)} 组；"
        f"符号总数 {problem.total_symbols}（上限 14）"
    )

    if not result.feasible or result.schedule is None or result.report is None:
        lines.append("")
        lines.append("结论: 未找到满足全部窗口组且所有码字均可恢复的日程。")
        lines.append(
            f"已检查时隙档: {list(result.horizon_slots_tried)}；"
            f"DP 记忆化状态数: {result.states_explored}"
        )
        lines.append("=" * 72)
        return "\n".join(lines)

    schedule = result.schedule
    report = result.report
    lines.append("")
    lines.append(
        f"最短日程: 完成时隙 last_slot = {schedule.last_slot} "
        f"（首时隙 {schedule.first_slot}，跨度 {schedule.span}，"
        f"占用时隙 {len(schedule.used_slots)} 个）"
    )
    lines.append("并列打破规则: 完成时隙相同 -> 码字编号字典序最小的交织序列 "
                 "-> (时隙,线路) 字典序最小放置")
    lines.append("")
    lines.append("日程明细（按发送顺序，同拍按线路规范序）:")
    lines.append(f"  {'序号':>2}  {'码字':>4}  {'码字内符号':>8}  {'时隙':>4}  {'线路':>6}")
    for order, p in enumerate(schedule.placements, start=1):
        lines.append(
            f"  {order:>2}  {p.codeword_id:>4}  {p.symbol_index:>8}  "
            f"{p.slot:>4}  {p.line:>6}"
        )
    lines.append("")
    lines.append(f"交织码字序列: {list(schedule.word)}")

    lines.append("")
    lines.append("-" * 72)
    lines.append("逐码字最坏擦除（跨全部窗口组取最大；重合窗口对同一符号只计一次）")
    lines.append("-" * 72)
    lines.append(
        f"  {'码字':>4}  {'符号数':>6}  {'修复容量':>8}  {'最坏擦除':>8}  {'结论':>8}"
    )
    for rep in report.codeword_reports:
        verdict = "可恢复" if rep.recoverable else "不可恢复"
        lines.append(
            f"  {rep.codeword_id:>4}  {rep.symbols:>6}  "
            f"{rep.max_erasures:>8}  {rep.worst_erasures:>8}  {verdict:>8}"
        )

    lines.append("")
    for rep in report.codeword_reports:
        lines.append(
            f"码字 {rep.codeword_id}: 最坏擦除 {rep.worst_erasures} 个符号"
            f"（修复容量 {rep.max_erasures}），对应窗口组:"
        )
        if not rep.worst_hits:
            lines.append("    （题目未提供窗口组，无擦除场景）")
            continue
        for hit in rep.worst_hits:
            erased = (
                ", ".join(f"符号#{idx}" for idx in hit.erased_symbol_indices)
                or "无符号"
            )
            lines.append(
                f"  - 窗口组 {hit.group_id}: 擦除 {hit.erased_count} 个符号 "
                f"[{erased}]"
            )
            if hit.covering_window_ids:
                for wid in hit.covering_window_ids:
                    lines.append(f"      对应窗口: {_window_text(result, wid)}")
            else:
                lines.append("      （该组窗口未覆盖本码字任何已发送符号）")

    lines.append("")
    lines.append(
        "总体结论: "
        + ("全部窗口组下所有码字均在修复容量内，日程满足恢复要求。"
           if report.all_recoverable
           else "存在码字在某窗口组下超过修复容量，日程不满足恢复要求。")
    )
    lines.append("=" * 72)
    return "\n".join(lines)


def format_report(result: SolveResult) -> str:
    """:func:`render_report` 的别名，便于公开 API 按名称调用。"""

    return render_report(result)


def print_report(result: SolveResult, stream: TextIO | None = None) -> None:
    """把报告打印到 ``stream``（默认标准输出）。"""

    print(render_report(result), file=stream or sys.stdout)
