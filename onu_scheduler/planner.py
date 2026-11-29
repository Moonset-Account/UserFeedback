"""周期授权规划核心：基于子集动态规划的精确优化。

优化目标（字典序）：
    1. 最大化如期抵达（中心接收窗口右端点不晚于该帧 deadline）的总字节；
    2. 在总字节相同的前提下，最小化周期末尾占用时刻
       （最后一个中心接收突发的右端点）。

状态定义：dp[(mask, last_frame, gear_id)] 表示已经选中 mask 中的帧、
最后一帧是 last_frame 且其使用档位 gear_id 时，按中心抵达时刻排布得到的
最优状态（字节最大、光标 cursor 最小，cursor 即下一突发可开始的时刻）。

突发规则：
    * 同一终端、同一档位的相邻帧并入同一突发，帧间背靠背、只计一次前导；
    * 切换终端或切换档位都开启新突发，新突发前面加上新终端 guard 矩阵中
      (上一突发档位, 本突发档位) 的保护间隔（未知键按 0）与一次前导；
    * 一个突发的最早中心开始时刻为 rtt + processing_time + preamble，
      因为授权命令最早在中心时刻 0 下发，经单程传播、终端处理后才能发射。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Frame, Scenario, Terminal
from .output import Burst, FrameWindow, Schedule


@dataclass(frozen=True)
class _Node:
    cursor: int          # 已排布部分在中心接收轴上的右端点
    bytes_: int          # 已选中帧的如期字节总数
    frame_idx: int       # 本状态最后加入的帧
    gear_id: str         # 该帧使用的档位
    new_burst: bool      # 该帧是否开启了一个新突发
    parent: tuple | None  # 父状态键，None 表示突发首帧（初始状态）


def _tx_slots(frame: Frame, rate: int) -> int:
    """帧在给定档位上的发送时隙数：ceil(bytes / rate)。"""
    return (frame.bytes_ + rate - 1) // rate


def _better(candidate: _Node, incumbent: _Node | None) -> bool:
    """字典序比较：字节优先，其次光标更小。"""
    if incumbent is None:
        return True
    if candidate.bytes_ != incumbent.bytes_:
        return candidate.bytes_ > incumbent.bytes_
    return candidate.cursor < incumbent.cursor


def plan(scenario: Scenario) -> Schedule:
    """对 scenario 执行精确规划，返回中心与终端本地两套时间表。"""
    frames = scenario.frames
    n = len(frames)

    # 预计算每帧在各可用档位上的发送时隙数。
    tx: list[dict[str, int]] = []
    for frame in frames:
        terminal = scenario.terminal(frame.terminal_id)
        tx.append({gear.gear_id: _tx_slots(frame, gear.rate) for gear in terminal.gears})

    # dp 键：(mask, last_frame_idx, gear_id) -> _Node
    dp: dict[tuple[int, int, str], _Node] = {}

    # 初始突发：任选一帧、任选其一个档位。
    for i, frame in enumerate(frames):
        terminal = scenario.terminal(frame.terminal_id)
        for gear in terminal.gears:
            start = terminal.rtt + terminal.processing_time + scenario.preamble
            end = start + tx[i][gear.gear_id]
            if end > frame.deadline:
                continue
            if scenario.period is not None and end > scenario.period:
                continue
            key = (1 << i, i, gear.gear_id)
            node = _Node(
                cursor=end,
                bytes_=frame.bytes_,
                frame_idx=i,
                gear_id=gear.gear_id,
                new_burst=True,
                parent=None,
            )
            if _better(node, dp.get(key)):
                dp[key] = node

    # 子集扩展：按 mask 递增保证父状态先于子状态处理。
    for mask in range(1, 1 << n):
        for last in range(n):
            if not (mask & (1 << last)):
                continue
            last_frame = frames[last]
            last_terminal = scenario.terminal(last_frame.terminal_id)
            for gear in last_terminal.gears:
                key = (mask, last, gear.gear_id)
                node = dp.get(key)
                if node is None:
                    continue
                for nxt in range(n):
                    if mask & (1 << nxt):
                        continue
                    next_frame = frames[nxt]
                    next_terminal = scenario.terminal(next_frame.terminal_id)
                    for next_gear in next_terminal.gears:
                        duration = tx[nxt][next_gear.gear_id]
                        same_burst = (
                            next_frame.terminal_id == last_frame.terminal_id
                            and next_gear.gear_id == gear.gear_id
                        )
                        if same_burst:
                            # 同终端同档位：并入当前突发，背靠背、无前导无保护。
                            start = node.cursor
                            end = start + duration
                        else:
                            # 新突发：保护间隔（由新终端矩阵给出）+ 前导，
                            # 且不得早于该终端自身授权链路允许的最早开光时刻。
                            gap = next_terminal.guard_between(gear.gear_id, next_gear.gear_id)
                            earliest_frame = (
                                next_terminal.rtt
                                + next_terminal.processing_time
                                + scenario.preamble
                            )
                            start = max(
                                node.cursor + gap + scenario.preamble,
                                earliest_frame,
                            )
                            end = start + duration
                        if end > next_frame.deadline:
                            continue
                        if scenario.period is not None and end > scenario.period:
                            continue
                        next_key = (mask | (1 << nxt), nxt, next_gear.gear_id)
                        candidate = _Node(
                            cursor=end,
                            bytes_=node.bytes_ + next_frame.bytes_,
                            frame_idx=nxt,
                            gear_id=next_gear.gear_id,
                            new_burst=not same_burst,
                            parent=key,
                        )
                        if _better(candidate, dp.get(next_key)):
                            dp[next_key] = candidate

    # 在全部状态（含空规划）中按字典序选最优。
    best_key: tuple[int, int, str] | None = None
    best_node: _Node | None = None
    for key, node in dp.items():
        if _better(node, best_node):
            best_node = node
            best_key = key

    if best_node is None or best_key is None:
        return _empty_schedule(scenario)

    # 回溯得到加入顺序（首帧 -> 末帧）。
    ordered_keys: list[tuple[int, int, str]] = []
    key: tuple[int, int, str] | None = best_key
    while key is not None:
        ordered_keys.append(key)
        key = dp[key].parent
    ordered_keys.reverse()
    steps = [dp[k] for k in ordered_keys]

    return _materialize(scenario, steps)


def _empty_schedule(scenario: Scenario) -> Schedule:
    return Schedule(
        center_timetable=(),
        terminal_timetables={t.terminal_id: () for t in scenario.terminals},
        frame_center_windows={},
        frame_local_windows={},
        selected_frame_ids=(),
        on_time_bytes=0,
        tail_time=0,
    )


def _materialize(scenario: Scenario, steps: list[_Node]) -> Schedule:
    """按回溯出的步骤重新推演时刻，构造两套时间表。"""
    frames = scenario.frames
    bursts: list[Burst] = []
    frame_center_windows: dict[str, FrameWindow] = {}
    frame_local_windows: dict[str, FrameWindow] = {}

    cursor = 0          # 上一帧在中心接收轴上的右端点
    prev_gear_id: str | None = None
    current: _MutableBurst | None = None

    for step in steps:
        frame = frames[step.frame_idx]
        terminal = scenario.terminal(frame.terminal_id)
        gear = terminal.gear(step.gear_id)
        duration = _tx_slots(frame, gear.rate)

        if step.new_burst:
            if current is not None:
                bursts.append(current.freeze(len(bursts)))
            if prev_gear_id is None:
                gap = 0
            else:
                gap = terminal.guard_between(prev_gear_id, step.gear_id)
            earliest_frame = (
                terminal.rtt + terminal.processing_time + scenario.preamble
            )
            # 帧的中心开始时刻；突发起点比它早一个前导。
            frame_center_start = max(
                cursor + gap + scenario.preamble, earliest_frame
            )
            burst_center_start = frame_center_start - scenario.preamble
            current = _MutableBurst(
                terminal=terminal,
                gear_id=step.gear_id,
                center_start=burst_center_start,
                preamble_slots=scenario.preamble,
            )
        else:
            assert current is not None
            assert current.terminal.terminal_id == frame.terminal_id
            assert current.gear_id == step.gear_id
            frame_center_start = cursor

        frame_center_end = frame_center_start + duration
        cursor = frame_center_end
        current.register_end(frame_center_end)

        center_window = FrameWindow(frame.frame_id, frame_center_start, frame_center_end)
        local_window = FrameWindow(
            frame.frame_id,
            frame_center_start - terminal.one_way_delay,
            frame_center_end - terminal.one_way_delay,
        )
        frame_center_windows[frame.frame_id] = center_window
        frame_local_windows[frame.frame_id] = local_window
        current.add_frame(center_window)
        prev_gear_id = step.gear_id

    if current is not None:
        bursts.append(current.freeze(len(bursts)))

    terminal_timetables: dict[str, list[Burst]] = {
        t.terminal_id: [] for t in scenario.terminals
    }
    for burst in bursts:
        terminal_timetables[burst.terminal_id].append(burst)

    selected = tuple(frames[s.frame_idx].frame_id for s in steps)
    on_time_bytes = sum(frames[s.frame_idx].bytes_ for s in steps)
    tail = bursts[-1].center_end if bursts else 0

    return Schedule(
        center_timetable=tuple(bursts),
        terminal_timetables={
            tid: tuple(seq) for tid, seq in terminal_timetables.items()
        },
        frame_center_windows=frame_center_windows,
        frame_local_windows=frame_local_windows,
        selected_frame_ids=selected,
        on_time_bytes=on_time_bytes,
        tail_time=tail,
    )


class _MutableBurst:
    """构造期使用的可变突发 accumulator。"""

    def __init__(self, terminal: Terminal, gear_id: str, center_start: int,
                 preamble_slots: int) -> None:
        self.terminal = terminal
        self.gear_id = gear_id
        self.center_start = center_start
        self.preamble_slots = preamble_slots
        self.center_end = center_start
        self.frames: list[FrameWindow] = []

    def register_end(self, end: int) -> None:
        self.center_end = end

    def add_frame(self, window: FrameWindow) -> None:
        self.frames.append(window)

    def freeze(self, index: int) -> Burst:
        owd = self.terminal.one_way_delay
        local_start = self.center_start - owd
        local_end = self.center_end - owd
        grant_send = self.center_start - self.terminal.rtt - self.terminal.processing_time
        return Burst(
            burst_index=index,
            terminal_id=self.terminal.terminal_id,
            gear_id=self.gear_id,
            center_start=self.center_start,
            center_end=self.center_end,
            preamble_slots=self.preamble_slots,
            local_start=local_start,
            local_end=local_end,
            grant_send_time=grant_send,
            frames=tuple(self.frames),
        )
