"""核心数据模型。

时隙一律使用输入中的整数坐标（通常从 0 或 1 开始连续编号），窗口区间为
闭区间 ``[start, end]``。线路标识在库内部统一为字符串；码字编号为整数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence

# 题面规定的搜索规模上限：全部码字的符号总数不超过 14。
MAX_TOTAL_SYMBOLS = 14


class SchedulerError(Exception):
    """排程库的基础异常。"""


class ProblemError(SchedulerError, ValueError):
    """输入题目不合法（字段缺失、编号重复、区间非法等）。"""


class NoFeasibleSchedule(SchedulerError):
    """在给定全部窗口组下不存在可恢复的最短日程。"""


@dataclass(frozen=True, order=True)
class Codeword:
    """一个纠错码字。

    Attributes:
        id: 码字编号（整数，并列打破时按此编号升序）。
        symbols: 该码字的符号数 n，符号在码字内保持 0..n-1 的原顺序。
        deadline: 最晚到齐时隙（含）；该码字每个符号的发送时隙都不得晚于它。
        max_erasures: 译码端对该码字可修复的擦除数（给定数量）。
    """

    id: int
    symbols: int
    deadline: int
    max_erasures: int


@dataclass(frozen=True)
class ErasureWindow:
    """某条线路上一段连续的擦除窗口（闭区间）。"""

    line: str
    start: int
    end: int
    id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.start, int) or not isinstance(self.end, int):
            raise ProblemError(f"窗口 {self.id!r} 的时隙端点必须是整数")
        if self.start > self.end:
            raise ProblemError(
                f"窗口 {self.id!r}（线路 {self.line}）起点 {self.start} 晚于终点 {self.end}"
            )

    @property
    def length(self) -> int:
        """窗口覆盖的时隙数（含两端）。"""

        return self.end - self.start + 1

    def covers(self, slot: int, line: str) -> bool:
        """该窗口是否擦除 ``(slot, line)`` 上的发送。"""

        return self.line == line and self.start <= slot <= self.end

    def label(self) -> str:
        wid = self.id if self.id is not None else f"line={self.line}"
        return f"{wid}(线路{self.line},时隙[{self.start},{self.end}])"


@dataclass(frozen=True)
class WindowGroup:
    """一次可同时发生的窗口组。

    ``windows`` 是 :class:`ErasureWindow` 的 id 序列；组内窗口可能重合，
    评估时按“符号”去重。
    """

    id: str
    windows: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Problem:
    """一道完整的交织排程题。"""

    codewords: tuple[Codeword, ...]
    availability: Mapping[int, Sequence[str]]
    windows: tuple[ErasureWindow, ...] = field(default_factory=tuple)
    groups: tuple[WindowGroup, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        validate_problem(self)

    @property
    def codeword_ids(self) -> tuple[int, ...]:
        return tuple(c.id for c in self.codewords)

    @property
    def total_symbols(self) -> int:
        return sum(c.symbols for c in self.codewords)

    @property
    def window_by_id(self) -> dict[str, ErasureWindow]:
        return {w.id: w for w in self.windows if w.id is not None}

    def lines_at(self, slot: int) -> tuple[str, ...]:
        lines = self.availability.get(slot, ())
        # 去重并保持输入顺序（资源排序时再按线路名规范化）。
        seen: set[str] = set()
        out: list[str] = []
        for line in lines:
            if line not in seen:
                seen.add(line)
                out.append(line)
        return tuple(out)


@dataclass(frozen=True)
class Placement:
    """一个符号在日程中的放置：某码字的第 ``symbol_index`` 个符号，
    于 ``slot`` 时隙在 ``line`` 线路上发送。"""

    codeword_id: int
    symbol_index: int
    slot: int
    line: str


@dataclass(frozen=True)
class Schedule:
    """一份完整日程。

    ``placements`` 按实际发送顺序排列，即按 ``(slot, 线路规范序)`` 升序；
    同一时隙两条线路并发时，按线路名的规范序排出先后（并发事件本身没有
    可观测的先后，该序仅用于确定性地落实“码字内符号保持原顺序”）。
    """

    placements: tuple[Placement, ...]

    @property
    def word(self) -> tuple[int, ...]:
        """交织序列：发送顺序上的码字编号序列（含重复）。"""

        return tuple(p.codeword_id for p in self.placements)

    @property
    def first_slot(self) -> int:
        return min(p.slot for p in self.placements)

    @property
    def last_slot(self) -> int:
        """日程的完成时隙（优化目标“最短日程”所最小化的量）。"""

        return max(p.slot for p in self.placements)

    @property
    def span(self) -> int:
        """从首个占用时隙到末个占用时隙的跨度（含两端）。"""

        return self.last_slot - self.first_slot + 1

    @property
    def used_slots(self) -> tuple[int, ...]:
        return tuple(sorted({p.slot for p in self.placements}))

    def placements_of(self, codeword_id: int) -> tuple[Placement, ...]:
        return tuple(p for p in self.placements if p.codeword_id == codeword_id)


@dataclass(frozen=True)
class GroupHit:
    """某个码字在某个窗口组下的最坏（或某一）擦除情况。"""

    group_id: str
    erased_symbol_indices: tuple[int, ...]
    """被擦除的码字内符号下标（已按符号去重、升序）。"""

    covering_window_ids: tuple[str, ...]
    """该组中实际覆盖到该码字符号的窗口 id（重合窗口不重复计符号）。"""

    @property
    def erased_count(self) -> int:
        return len(self.erased_symbol_indices)


@dataclass(frozen=True)
class CodewordReport:
    """逐码字的最坏擦除报告。"""

    codeword_id: int
    symbols: int
    max_erasures: int
    worst_erasures: int
    recoverable: bool
    worst_hits: tuple[GroupHit, ...]
    """达到最坏擦除数的全部窗口组及其覆盖窗口。"""


@dataclass(frozen=True)
class Report:
    """整份题目的逐码字评估结果。"""

    codeword_reports: tuple[CodewordReport, ...]
    all_recoverable: bool

    def for_codeword(self, codeword_id: int) -> CodewordReport:
        for rep in self.codeword_reports:
            if rep.codeword_id == codeword_id:
                return rep
        raise KeyError(f"未知码字编号: {codeword_id}")

    def worst_erasures(self, codeword_id: int) -> int:
        return self.for_codeword(codeword_id).worst_erasures


@dataclass(frozen=True)
class SolveResult:
    """求解结果。"""

    problem: Problem
    feasible: bool
    schedule: Schedule | None
    report: Report | None
    horizon_slots_tried: tuple[int, ...] = field(default_factory=tuple)
    states_explored: int = 0

    def require_schedule(self) -> Schedule:
        if not self.feasible or self.schedule is None:
            raise NoFeasibleSchedule(
                "不存在满足全部窗口组且各码字擦除不超过修复能力的日程"
            )
        return self.schedule


def validate_problem(problem: Problem) -> None:
    """对题目做完整性与一致性校验，非法时抛出 :class:`ProblemError`。"""

    if not problem.codewords:
        raise ProblemError("至少需要一个码字")

    ids = [c.id for c in problem.codewords]
    if len(set(ids)) != len(ids):
        raise ProblemError(f"码字编号重复: {ids}")
    if any(c.symbols <= 0 for c in problem.codewords):
        raise ProblemError("每个码字的符号数必须为正整数")
    if any(c.max_erasures < 0 for c in problem.codewords):
        raise ProblemError("max_erasures 不能为负")
    total = sum(c.symbols for c in problem.codewords)
    if total > MAX_TOTAL_SYMBOLS:
        raise ProblemError(
            f"题面支持的符号总数上限为 {MAX_TOTAL_SYMBOLS}，当前为 {total}"
        )

    if not problem.availability:
        raise ProblemError("availability 为空：没有任何时隙提供可用线路")

    window_ids: set[str] = set()
    for w in problem.windows:
        if w.id is None:
            raise ProblemError("每个擦除窗口都必须有 id")
        if w.id in window_ids:
            raise ProblemError(f"擦除窗口 id 重复: {w.id}")
        window_ids.add(w.id)
        # 窗口所在线路至少应在某个时隙的可用线路中出现。
        if not any(w.line in lines for lines in problem.availability.values()):
            raise ProblemError(
                f"窗口 {w.id} 的线路 {w.line!r} 从未在任何时隙可用"
            )

    group_ids: set[str] = set()
    for g in problem.groups:
        if g.id in group_ids:
            raise ProblemError(f"窗口组 id 重复: {g.id}")
        group_ids.add(g.id)
        if not g.windows:
            raise ProblemError(f"窗口组 {g.id} 为空")
        for wid in g.windows:
            if wid not in window_ids:
                raise ProblemError(
                    f"窗口组 {g.id} 引用了不存在的窗口 id: {wid}"
                )
