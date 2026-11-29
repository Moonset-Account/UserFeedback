"""时间表回放检查：不依赖规划器的独立边界复核。

回放以中心接收轴为主轴重放每个突发，并同步换算各终端本地发射轴，
检查项覆盖：
    * 结构完整性（终端/档位/帧引用、帧不重复、窗口一致）；
    * 共享光纤互不相撞（中心接收窗口含前导互不重叠）；
    * 突发内帧背靠背、发送时隙等于 ceil(bytes/rate)；
    * 突发间保护间隔满足新终端的 guard 矩阵，且每个新突发带前导；
    * 授权链路：grant 下发 + 单程传播 + 处理时间 <= 本地发射开始；
    * 各帧中心接收右端点不晚于 deadline；period 给出时不越周期边界；
    * 终端本地时间表与中心时间表严格相差一个单程传播时延；
    * 同一终端本地突发互不重叠。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Scenario
from .output import Burst, Schedule


@dataclass
class ReplayReport:
    ok: bool
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    center_events: int = 0
    scheduled_frames: int = 0
    on_time_bytes: int = 0
    tail_time: int = 0

    def fail(self, message: str) -> None:
        self.violations.append(message)
        self.ok = False

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def _is_nonneg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def replay(scenario: Scenario, schedule: Schedule) -> ReplayReport:
    """对 schedule 做独立回放，返回 ReplayReport。"""
    report = ReplayReport(ok=True)
    frames_by_id = {frame.frame_id: frame for frame in scenario.frames}

    # ---- 结构与引用检查 -------------------------------------------------
    seen_frames: set[str] = set()
    center_bursts = schedule.center_timetable
    for index, burst in enumerate(center_bursts):
        if burst.burst_index != index:
            report.fail(f"突发 {index} 的 burst_index={burst.burst_index} 与位置不符")
        try:
            terminal = scenario.terminal(burst.terminal_id)
        except KeyError:
            report.fail(f"突发 {index} 引用未知终端 {burst.terminal_id}")
            continue
        try:
            gear = terminal.gear(burst.gear_id)
        except KeyError:
            report.fail(f"突发 {index} 引用终端 {terminal.terminal_id} 的未知档位 {burst.gear_id}")
            continue
        for name, value in (
            ("center_start", burst.center_start),
            ("center_end", burst.center_end),
            ("local_start", burst.local_start),
            ("local_end", burst.local_end),
            ("grant_send_time", burst.grant_send_time),
            ("preamble_slots", burst.preamble_slots),
        ):
            if not _is_nonneg_int(value):
                report.fail(f"突发 {index} 的 {name}={value} 不是非负整数时隙")
        if burst.center_end <= burst.center_start:
            report.fail(f"突发 {index} 中心窗口为空或反向")
        if not burst.frames:
            report.fail(f"突发 {index} 不包含任何帧")
            continue
        expected_frame_start = burst.center_start + burst.preamble_slots
        for window in burst.frames:
            frame = frames_by_id.get(window.frame_id)
            if frame is None:
                report.fail(f"突发 {index} 引用未知帧 {window.frame_id}")
                continue
            if frame.terminal_id != terminal.terminal_id:
                report.fail(f"帧 {frame.frame_id} 出现在终端 {terminal.terminal_id} 的突发中")
            if window.frame_id in seen_frames:
                report.fail(f"帧 {window.frame_id} 被重复调度")
            seen_frames.add(window.frame_id)
            if not _is_nonneg_int(window.start) or not _is_nonneg_int(window.end) \
                    or window.end <= window.start:
                report.fail(f"帧 {window.frame_id} 窗口非法：{window.start}..{window.end}")
                continue
            if window.start != expected_frame_start:
                report.fail(
                    f"帧 {window.frame_id} 起始 {window.start} 不等于前导后位置 "
                    f"{expected_frame_start}"
                )
            expected_slots = (frame.bytes_ + gear.rate - 1) // gear.rate
            if window.end - window.start != expected_slots:
                report.fail(
                    f"帧 {window.frame_id} 占用 {window.end - window.start} 时隙，"
                    f"档位 {gear.gear_id} 要求 {expected_slots}"
                )
            expected_frame_start = window.end

        if burst.frames[-1].end != burst.center_end:
            report.fail(f"突发 {index} 末帧右端点 {burst.frames[-1].end} != 突发右端点 {burst.center_end}")
        if burst.preamble_slots != scenario.preamble:
            report.fail(
                f"突发 {index} 前导 {burst.preamble_slots} 与场景配置 {scenario.preamble} 不符"
            )

    # ---- 中心轴：相撞、保护间隔、前导、授权链路、deadline、period --------
    previous: Burst | None = None
    for burst in center_bursts:
        terminal = scenario.terminal(burst.terminal_id)
        gear = terminal.gear(burst.gear_id)

        if previous is not None:
            if burst.center_start < previous.center_end:
                report.fail(
                    f"中心接收窗口相撞：突发 {burst.burst_index} 在 "
                    f"{burst.center_start} 开始，但前一突发到 {previous.center_end} 才结束"
                )
            required_gap = terminal.guard_between(previous.gear_id, burst.gear_id)
            # 突发窗口已含自身前导，因此两个突发窗口之间只需留出 guard。
            actual_gap = burst.center_start - previous.center_end
            if actual_gap < required_gap:
                report.fail(
                    f"突发 {burst.burst_index} 与前一突发间隔 {actual_gap} 时隙，"
                    f"小于要求的保护间隔 {required_gap}"
                )
            if (
                previous.terminal_id == burst.terminal_id
                and previous.gear_id == burst.gear_id
            ):
                report.warn(
                    f"相邻突发 {previous.burst_index}/{burst.burst_index} 同终端同档位，"
                    "可合并为一次开光以节省前导"
                )

        # 任何突发的前导开始都不得早于该终端授权链路允许的最早开光时刻。
        earliest_burst = terminal.rtt + terminal.processing_time
        if burst.center_start < earliest_burst:
            report.fail(
                f"突发 {burst.burst_index} 中心开始 {burst.center_start} 早于终端 "
                f"{terminal.terminal_id} 授权链路最早开光时刻 {earliest_burst}"
                f"（rtt={terminal.rtt} + 处理={terminal.processing_time}）"
            )

        # 授权命令下发时刻与本地发射轴换算。
        expected_grant = (
            burst.center_start - terminal.rtt - terminal.processing_time
        )
        if burst.grant_send_time != expected_grant:
            report.fail(
                f"突发 {burst.burst_index} grant 下发 {burst.grant_send_time} "
                f"不等于推算值 {expected_grant}"
            )
        if burst.grant_send_time < 0:
            report.fail(f"突发 {burst.burst_index} 授权命令需在负时刻 {burst.grant_send_time} 下发")
        if burst.local_start != burst.center_start - terminal.one_way_delay:
            report.fail(f"突发 {burst.burst_index} 本地开始与中心开始不差一个单程时延")
        if burst.local_end != burst.center_end - terminal.one_way_delay:
            report.fail(f"突发 {burst.burst_index} 本地结束与中心结束不差一个单程时延")

        for window in burst.frames:
            frame = frames_by_id[window.frame_id]
            if window.end > frame.deadline:
                report.fail(
                    f"帧 {frame.frame_id} 中心抵达右端点 {window.end} 晚于最晚抵达时刻 "
                    f"{frame.deadline}"
                )
            if scenario.period is not None and window.end > scenario.period:
                report.fail(f"帧 {frame.frame_id} 越过周期边界 {scenario.period}")
            local_window = schedule.frame_local_windows.get(frame.frame_id)
            center_window = schedule.frame_center_windows.get(frame.frame_id)
            if center_window != window:
                report.fail(f"帧 {frame.frame_id} 的中心窗口索引与突发内窗口不一致")
            if local_window is None:
                report.fail(f"帧 {frame.frame_id} 缺少本地发射窗口")
            elif (
                local_window.start != window.start - terminal.one_way_delay
                or local_window.end != window.end - terminal.one_way_delay
            ):
                report.fail(f"帧 {frame.frame_id} 本地窗口与中心窗口不差一个单程时延")

        if scenario.period is not None and burst.center_end > scenario.period:
            report.fail(f"突发 {burst.burst_index} 越过周期边界 {scenario.period}")
        previous = burst

    # ---- 终端本地时间表：完整性与本地互不重叠 ---------------------------
    local_by_terminal: dict[str, list[Burst]] = {}
    for terminal in scenario.terminals:
        seq = list(schedule.terminal_timetables.get(terminal.terminal_id, ()))
        local_by_terminal[terminal.terminal_id] = seq
        last_end = 0
        for local_burst in seq:
            matching = center_bursts[local_burst.burst_index]
            if matching is not local_burst:
                report.fail(
                    f"终端 {terminal.terminal_id} 本地突发 {local_burst.burst_index} "
                    "与中心时间表对象不一致"
                )
            if local_burst.terminal_id != terminal.terminal_id:
                report.fail(f"终端 {terminal.terminal_id} 的本地表混入其他终端突发")
            if local_burst.local_start < last_end:
                report.fail(
                    f"终端 {terminal.terminal_id} 本地突发在 {local_burst.local_start} "
                    f"与前一突发（结束于 {last_end}）重叠"
                )
            last_end = local_burst.local_end
    for tid, seq in schedule.terminal_timetables.items():
        if tid not in local_by_terminal:
            report.fail(f"本地时间表出现未知终端 {tid}")

    # ---- 汇总字段一致性 -------------------------------------------------
    expected_selected = tuple(
        window.frame_id for burst in center_bursts for window in burst.frames
    )
    if schedule.selected_frame_ids != expected_selected:
        report.fail("selected_frame_ids 与中心时间表顺序不一致")
    expected_bytes = sum(frames_by_id[fid].bytes_ for fid in seen_frames)
    if schedule.on_time_bytes != expected_bytes:
        report.fail(
            f"on_time_bytes={schedule.on_time_bytes} 与实际调度字节 {expected_bytes} 不符"
        )
    expected_tail = center_bursts[-1].center_end if center_bursts else 0
    if schedule.tail_time != expected_tail:
        report.fail(f"tail_time={schedule.tail_time} 与实际末尾 {expected_tail} 不符")

    report.center_events = len(center_bursts)
    report.scheduled_frames = len(seen_frames)
    report.on_time_bytes = expected_bytes
    report.tail_time = expected_tail
    return report
