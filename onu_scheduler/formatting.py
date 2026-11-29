"""时间表的可读文本渲染，便于人工核对回放结果。"""

from __future__ import annotations

from .model import Scenario
from .output import Schedule


def render_schedule(scenario: Scenario, schedule: Schedule) -> str:
    """返回中心接收表 + 各终端本地发射表的多行文本。"""
    lines: list[str] = []
    lines.append("=== 中心接收时间表（信号抵达中心的时隙坐标）===")
    if not schedule.center_timetable:
        lines.append("（空规划：没有任何帧能如期抵达）")
    for burst in schedule.center_timetable:
        terminal = scenario.terminal(burst.terminal_id)
        lines.append(
            f"突发#{burst.burst_index} 终端={burst.terminal_id} 档位={burst.gear_id} "
            f"中心[{burst.center_start}, {burst.center_end}) "
            f"前导{burst.preamble_slots} grant下发@{burst.grant_send_time} "
            f"rtt={terminal.rtt} 处理={terminal.processing_time}"
        )
        for window in burst.frames:
            frame = next(f for f in scenario.frames if f.frame_id == window.frame_id)
            lines.append(
                f"  帧 {window.frame_id:>4} 中心[{window.start}, {window.end}) "
                f"deadline={frame.deadline} bytes={frame.bytes_}"
            )

    lines.append("")
    lines.append("=== 各终端本地发射时间表（终端自身时隙坐标）===")
    for terminal in scenario.terminals:
        seq = schedule.terminal_timetables.get(terminal.terminal_id, ())
        lines.append(
            f"-- 终端 {terminal.terminal_id}（单程传播={terminal.one_way_delay}，"
            f"rtt={terminal.rtt}）--"
        )
        if not seq:
            lines.append("  （本周期无发射）")
        for burst in seq:
            lines.append(
                f"突发#{burst.burst_index} 档位={burst.gear_id} "
                f"本地[{burst.local_start}, {burst.local_end}) "
                f"grant@{burst.grant_send_time} -> 最早可发射@"
                f"{burst.grant_send_time + terminal.one_way_delay + terminal.processing_time}"
            )
            for window in burst.frames:
                local = schedule.frame_local_windows[window.frame_id]
                lines.append(f"  帧 {window.frame_id:>4} 本地[{local.start}, {local.end})")

    lines.append("")
    lines.append(
        f"如期字节={schedule.on_time_bytes} 周期末尾占用时刻={schedule.tail_time} "
        f"已调度帧={len(schedule.selected_frame_ids)}/{len(scenario.frames)}"
    )
    return "\n".join(lines)
