"""规划问题的数据模型与输入校验。

时间单位统一为整数时隙：
    * 所有时刻、时延、帧长、前导长度、处理时间均为整数时隙；
    * 单程传播时延 ``one_way_delay`` 为整数，往返时延恒为其两倍；
    * 帧不可拆分：一帧必须在同一终端、同一档位的一次连续发送内完成。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Gear:
    """一个发送档位。

    rate 表示每个时隙可承载的字节数（正整数），帧发送时隙数为
    ``ceil(bytes_ / rate)``，最后一个时隙未填满也按整时隙占用。
    """

    gear_id: str
    rate: int

    def __post_init__(self) -> None:
        if not isinstance(self.gear_id, str) or not self.gear_id:
            raise ValueError("gear_id 必须是非空字符串")
        if not isinstance(self.rate, int) or isinstance(self.rate, bool) or self.rate <= 0:
            raise ValueError(f"档位 {self.gear_id} 的 rate 必须是正整数")


@dataclass(frozen=True)
class Terminal:
    """一个光终端。

    one_way_delay 是终端到中心的单程传播时延（整数时隙），
    往返时延 rtt = 2 * one_way_delay。
    processing_time 是终端收到授权命令后到可以开始发射所需的处理时隙。
    guard 是从其他档位切换到本终端各档位所需的保护间隔矩阵，
    键为 (上一帧档位 id, 本帧档位 id)；缺省键按 0 处理，
    同档位连续发送同样按该矩阵查询（通常配置为 0）。
    """

    terminal_id: str
    one_way_delay: int
    processing_time: int
    gears: tuple[Gear, ...]
    guard: dict[tuple[str, str], int]

    def __post_init__(self) -> None:
        if not isinstance(self.terminal_id, str) or not self.terminal_id:
            raise ValueError("terminal_id 必须是非空字符串")
        if (
            not isinstance(self.one_way_delay, int)
            or isinstance(self.one_way_delay, bool)
            or self.one_way_delay < 0
        ):
            raise ValueError(f"终端 {self.terminal_id} 的 one_way_delay 必须是非负整数")
        if (
            not isinstance(self.processing_time, int)
            or isinstance(self.processing_time, bool)
            or self.processing_time < 0
        ):
            raise ValueError(f"终端 {self.terminal_id} 的 processing_time 必须是非负整数")
        if not self.gears:
            raise ValueError(f"终端 {self.terminal_id} 至少需要一个档位")
        gear_ids: set[str] = set()
        for gear in self.gears:
            if not isinstance(gear, Gear):
                raise ValueError("gears 必须全部是 Gear 实例")
            if gear.gear_id in gear_ids:
                raise ValueError(f"终端 {self.terminal_id} 的档位 id 重复：{gear.gear_id}")
            gear_ids.add(gear.gear_id)
        if not isinstance(self.guard, dict):
            raise ValueError("guard 必须是字典")
        for (a, b), gap in self.guard.items():
            if not (isinstance(a, str) and isinstance(b, str)):
                raise ValueError(
                    f"终端 {self.terminal_id} 的 guard 键必须是 (str, str)"
                )
            if not isinstance(gap, int) or isinstance(gap, bool) or gap < 0:
                raise ValueError(f"终端 {self.terminal_id} 的 guard 值必须是非负整数")

    @property
    def rtt(self) -> int:
        """往返时延（时隙），恒为单程时延的两倍。"""
        return 2 * self.one_way_delay

    def gear(self, gear_id: str) -> Gear:
        for gear in self.gears:
            if gear.gear_id == gear_id:
                return gear
        raise KeyError(f"终端 {self.terminal_id} 不存在档位 {gear_id}")

    def guard_between(self, previous_gear_id: str | None, gear_id: str) -> int:
        """返回切到 gear_id 所需的保护间隔；没有上一帧（突发首帧）时为 0。"""
        if previous_gear_id is None:
            return 0
        return self.guard.get((previous_gear_id, gear_id), 0)


@dataclass(frozen=True)
class Frame:
    """一帧待发数据，不可拆分。"""

    frame_id: str
    terminal_id: str
    bytes_: int
    deadline: int

    def __post_init__(self) -> None:
        if not isinstance(self.frame_id, str) or not self.frame_id:
            raise ValueError("frame_id 必须是非空字符串")
        if not isinstance(self.terminal_id, str) or not self.terminal_id:
            raise ValueError("frame 的 terminal_id 必须是非空字符串")
        if not isinstance(self.bytes_, int) or isinstance(self.bytes_, bool) or self.bytes_ <= 0:
            raise ValueError(f"帧 {self.frame_id} 的 bytes_ 必须是正整数")
        if not isinstance(self.deadline, int) or isinstance(self.deadline, bool) or self.deadline < 0:
            raise ValueError(f"帧 {self.frame_id} 的 deadline 必须是非负整数")


@dataclass(frozen=True)
class Scenario:
    """一次周期授权规划的完整输入。

    preamble 是每次开光（一个突发）的前导长度（时隙）。同一终端在同一档位
    上连续发送多帧只算一次前导；切换终端或切换档位都会开启新突发。
    period 为周期长度（时隙），None 表示不限制周期边界，仅按各帧 deadline
    约束最晚抵达时刻；给出时所有中心接收窗口必须落在 [0, period] 内。
    """

    terminals: tuple[Terminal, ...]
    frames: tuple[Frame, ...]
    preamble: int
    period: int | None = None

    def __post_init__(self) -> None:
        if not self.terminals:
            raise ValueError("scenario 至少需要一个终端")
        terminal_ids: set[str] = set()
        for terminal in self.terminals:
            if not isinstance(terminal, Terminal):
                raise ValueError("terminals 必须全部是 Terminal 实例")
            if terminal.terminal_id in terminal_ids:
                raise ValueError(f"终端 id 重复：{terminal.terminal_id}")
            terminal_ids.add(terminal.terminal_id)
        if (
            not isinstance(self.preamble, int)
            or isinstance(self.preamble, bool)
            or self.preamble < 0
        ):
            raise ValueError("preamble 必须是非负整数")
        if self.period is not None and (
            not isinstance(self.period, int) or isinstance(self.period, bool) or self.period < 0
        ):
            raise ValueError("period 必须是非负整数或 None")
        frame_ids: set[str] = set()
        for frame in self.frames:
            if not isinstance(frame, Frame):
                raise ValueError("frames 必须全部是 Frame 实例")
            if frame.frame_id in frame_ids:
                raise ValueError(f"帧 id 重复：{frame.frame_id}")
            frame_ids.add(frame.frame_id)
            if frame.terminal_id not in terminal_ids:
                raise ValueError(f"帧 {frame.frame_id} 引用了未知终端 {frame.terminal_id}")
        if len(self.frames) > 12:
            raise ValueError("本规划器至多支持 12 帧")

    def terminal(self, terminal_id: str) -> Terminal:
        for terminal in self.terminals:
            if terminal.terminal_id == terminal_id:
                return terminal
        raise KeyError(f"未知终端 {terminal_id}")
