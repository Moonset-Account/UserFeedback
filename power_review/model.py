"""数据模型：供电轨迹复核问题的输入与输出。

时间按分钟离散化，整数时刻 ``t`` 表示第 t 个分钟边界（t=0 为初始边界）。
第 t 分钟（t=0..T-1）在边界 t 与 t+1 之间。电量一律以整数单位记录。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 设备状态
POWER_ON = "on"
POWER_OFF = "off"

# 开机后的耗电档位
MODE_WORK = "work"
MODE_STANDBY = "standby"


@dataclass
class Reading:
    """边界时刻 ``time`` 的表头读数：电量满足 ``low <= level <= high``。"""

    time: int
    low: int
    high: int


@dataclass
class SwapEvent:
    """在边界时刻 ``time`` 发生换电。

    换上的电池电量为整数，取值范围 ``low <= level <= high``（闭区间）。
    换电后设备必然处于关机状态，再次开机另计一次开机额外耗电。
    同一时刻至多允许一个换电事件。
    """

    time: int
    low: int
    high: int


@dataclass
class Problem:
    """一次供电轨迹复核的完整输入。

    参数
    ----
    horizon:
        分钟数 T，电量序列有 T+1 个边界（0..T）。
    capacity:
        电池电量上限 C（整数单位）。
    charge:
        逐分钟的有限充电电流档（整数电量单位/分钟），长度必须等于 horizon。
        当分钟先充电，超出上限的部分丢弃，再扣耗电。
    work_draw:
        开机且工作时每分钟耗电（整数）。
    standby_draw:
        开机且待机时每分钟耗电（整数）。
    boot_cost:
        从关机到开机（重新开机）的一次额外耗电（整数，默认 1），
        在开机的那一分钟内与档位耗电一起扣除。
    initial_level_low / initial_level_high:
        初始边界 t=0 的电量整数闭区间。
    initial_power:
        初始设备状态，"on" 或 "off"，默认 "off"。
    required_on:
        必须开机的分钟下标集合（如有设备日志的分钟）。
    required_work:
        必须处于工作档（而非待机）的分钟下标集合。
    gap:
        被复核的缺口（无设备日志的连续分钟闭区间 [gap_start, gap_end]），
        最长连续关机时长仅统计落在该缺口内的关机分钟。
    swaps:
        换电事件列表。
    readings:
        若干边界时刻的表头读数区间。
    """

    horizon: int
    capacity: int
    charge: list[int]
    work_draw: int
    standby_draw: int
    initial_level_low: int
    initial_level_high: int
    gap_start: int
    gap_end: int
    boot_cost: int = 1
    initial_power: str = POWER_OFF
    required_on: frozenset[int] = field(default_factory=frozenset)
    required_work: frozenset[int] = field(default_factory=frozenset)
    swaps: list[SwapEvent] = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)

    def in_gap(self, minute: int) -> bool:
        return self.gap_start <= minute <= self.gap_end


@dataclass
class Explanation:
    """达到某个极值的完整可行解释（逐分钟序列）。

    序列下标均为分钟 t=0..T-1；level_before/level_after 长度为 T+1，
    对应边界 0..T 的电量。换电分钟的 level_before 是换上的新电池电量。
    """

    longest_off_run: int
    power: list[str]                 # on / off
    mode: list[str]                  # work / standby / off
    charge_input: list[int]          # 逐分钟实际输入（丢弃前的充电档）
    draw: list[int]                  # 逐分钟总耗电（档位耗电 + 开机额外耗电）
    boot: list[bool]                 # 该分钟是否发生重新开机
    level_before: list[int]          # 边界 t 充放电前的电量
    level_after: list[int]           # 边界 t+1 的电量
    swapped: list[bool]              # 该分钟开始时是否发生换电（长度 T）
    swap_level: list[int | None]     # 按边界索引的换电电量（长度 T+1，
                                     # 非换电边界为 None；含最终边界换电）
    feasible: bool = True
    error: str | None = None


@dataclass
class ReviewResult:
    """复核结论。"""

    feasible: bool
    min_longest_off_run: int | None
    max_longest_off_run: int | None
    min_explanation: Explanation | None
    max_explanation: Explanation | None
    earliest_unsatisfiable_reading: Reading | None
    reason: str
