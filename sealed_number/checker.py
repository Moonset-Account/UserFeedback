"""机械字轮封存流水号取证核对器。

语义约定（与题面一一对应）：

* 每一枚字轮有自己的字符环 ``ring`` 和带动齿位 ``carry_char``。
* 每次压印最低位（下标 0）前进一格；某字轮**到达**自己的带动齿位的那一次
  前进，会带动相邻高位再走一格，带动可逐级递归传播。
* 两枚相邻印记之间给出的 ``gap`` 是两者之间**遗漏的压印张数** g；
  因此从第 i 枚到第 i+1 枚印记，字轮实际前进次数为 d = g + 1。
* 更换字轮不产生压印：只把指定轮重置到给定位置，其余轮保持原状态。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "Wheel",
    "Impression",
    "Replacement",
    "CheckResult",
    "InvalidInputError",
    "InconsistentRecordError",
    "step",
    "advance",
    "simulate",
    "analyze",
]


class InvalidInputError(ValueError):
    """输入描述本身不合法（区别于记录在逻辑上不相容）。"""


class InconsistentRecordError(ValueError):
    """整段记录找不到任何共同的初始状态（全局不相容）。"""


@dataclass(frozen=True)
class Wheel:
    """一枚机械字轮。

    ring: 字符环，按下标 0..L-1 排列，字符不可重复。
    carry_char: 带动齿位字符；字轮前进到该字符所在齿位时带动高位。
    """

    ring: tuple
    carry_char: Any

    def __post_init__(self) -> None:
        ring = tuple(self.ring)
        if len(ring) == 0:
            raise InvalidInputError("字轮字符环不能为空")
        if len(set(ring)) != len(ring):
            raise InvalidInputError(f"字轮字符环存在重复字符: {ring!r}")
        if self.carry_char not in ring:
            raise InvalidInputError(
                f"带动齿位字符 {self.carry_char!r} 不在字符环 {ring!r} 中"
            )
        object.__setattr__(self, "ring", ring)

    @property
    def size(self) -> int:
        return len(self.ring)

    @property
    def carry_index(self) -> int:
        return self.ring.index(self.carry_char)

    def index_of(self, char: Any) -> int:
        try:
            return self.ring.index(char)
        except ValueError:
            raise InvalidInputError(
                f"字符 {char!r} 不在字轮字符环 {self.ring!r} 中"
            ) from None


@dataclass(frozen=True)
class Impression:
    """一枚部分可读印记。

    marks 长度等于字轮数；每位为读到的字符，或 None 表示该位无法辨认。
    """

    marks: tuple
    label: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "marks", tuple(self.marks))

    @property
    def width(self) -> int:
        return len(self.marks)

    @classmethod
    def from_str(cls, text: str, blank: str = "*", label: Optional[str] = None) -> "Impression":
        """便捷构造：text 中 blank 位置视为无法辨认。"""
        if len(blank) != 1:
            raise InvalidInputError("blank 必须是单个字符")
        return cls(tuple(None if ch == blank else ch for ch in text), label)


@dataclass(frozen=True)
class Replacement:
    """一次更换字轮记录。

    reset: {字轮下标: 更换后该轮所处字符}，只重置列出的轮。
    after: 更换发生在哪一枚印记之后；None 表示发生在第一枚印记之前。
           更换不产生压印，其他轮保持原状态。
    """

    reset: Mapping[int, Any]
    after: Optional[int] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "reset", dict(self.reset))
        if not self.reset:
            raise InvalidInputError("更换记录至少要重置一个字轮")


@dataclass(frozen=True)
class CheckResult:
    """核对结果。

    consistent: 整段记录是否相容（存在共同初始状态与各段遗漏张数的解释）。
    determined: 每枚印记每位“必然可确定”的字符；无法唯一确定时为 None。
    possibilities: 每枚印记每位在所有全局可行解释下可能出现的字符（按环序）。
    possible_impression_counts: 两枚指定印记之间可能的实际压印次数（前进次数）。
    query: 计次查询所针对的两枚印记下标。
    """

    consistent: bool
    determined: list = field(default_factory=list)
    possibilities: list = field(default_factory=list)
    possible_impression_counts: tuple = ()
    query: Optional[tuple] = None
    wheels: Optional[tuple] = None

    def raise_if_inconsistent(self) -> "CheckResult":
        if not self.consistent:
            raise InconsistentRecordError("整段记录不相容：局部可行但找不到共同初始状态")
        return self


def _advance_wheel(wheel: Wheel, start: int, advances: int) -> tuple[int, int]:
    """单轮在收到 advances 次前进后的 (末位下标, 带动高位的次数)。

    带动规则：前进中每“到达”一次带动齿位 p，就向高位输出一次带动。
    起点本身停在 p 上不计数（带动只由前进到达产生）。
    计数即落在 p 上的终点位置 p, p+L, p+2L, ... 中满足
    p+kL > start（严格在起点之后）且 <= start+advances 的个数。
    """
    if advances < 0:
        raise InvalidInputError("前进次数不能为负")
    total = start + advances
    end = total % wheel.size
    p = wheel.carry_index
    # 到达齿位的位置为 p, p+L, p+2L, ...；其中严格位于起点之后、不超过终点
    # 的个数即两次整除（Python // 对负数同样是向下取整）之差。
    carries = (total - p) // wheel.size - (start - p) // wheel.size
    return end, carries


def step(wheels: Sequence[Wheel], state: tuple) -> tuple:
    """执行一次压印，返回新的完整字轮状态（下标 0 为最低位）。"""
    out = list(state)
    pushes = 1
    i = 0
    while pushes and i < len(out):
        out[i], pushes = _advance_wheel(wheels[i], out[i], pushes)
        i += 1
    return tuple(out)


def advance(wheels: Sequence[Wheel], state: tuple, steps: int) -> tuple:
    """从 state 连续压印 steps 次后的状态（闭式递推，不逐次模拟）。"""
    if steps < 0:
        raise InvalidInputError("压印次数不能为负")
    out = list(state)
    pushes = steps
    for i in range(len(out)):
        if pushes == 0:
            break
        out[i], pushes = _advance_wheel(wheels[i], out[i], pushes)
    return tuple(out)


def simulate(wheels: Sequence[Wheel], state: tuple, steps: int) -> list:
    """逐次压印 steps 次，返回包含初始状态在内的全部状态（用于独立参照验证）。"""
    history = [tuple(state)]
    current = tuple(state)
    for _ in range(steps):
        current = step(wheels, current)
        history.append(current)
    return history


def _apply_replacements(wheels: Sequence[Wheel], state: tuple, reps: Sequence[Replacement]) -> tuple:
    out = list(state)
    for rep in reps:
        for idx, char in rep.reset.items():
            out[idx] = wheels[idx].index_of(char)
    return tuple(out)


def _matches(state: tuple, wheels: Sequence[Wheel], impression: Impression) -> bool:
    for idx, mark in enumerate(impression.marks):
        if mark is not None and wheels[idx].ring[state[idx]] != mark:
            return False
    return True


def _normalize_gaps(gaps: Sequence, impression_count: int) -> list:
    if len(gaps) != impression_count - 1:
        raise InvalidInputError(
            f"gaps 长度 {len(gaps)} 应等于印记间隔数 {impression_count - 1}"
        )
    normalized = []
    for g in gaps:
        if isinstance(g, int) and not isinstance(g, bool):
            choices = (g,)
        else:
            try:
                choices = tuple(sorted(set(g)))
            except TypeError as exc:
                raise InvalidInputError(f"无法理解的遗漏张数描述: {g!r}") from exc
        if not choices:
            raise InvalidInputError("每个间隔至少要给出一种可能的遗漏张数")
        if any((not isinstance(v, int)) or isinstance(v, bool) or v < 0 for v in choices):
            raise InvalidInputError(f"遗漏张数必须是非负整数: {choices!r}")
        normalized.append(choices)
    return normalized


def analyze(
    wheels: Sequence[Wheel],
    impressions: Sequence,
    gaps: Sequence,
    replacements: Iterable[Replacement] = (),
    query: Optional[tuple] = None,
) -> CheckResult:
    """对一段封存流水号记录做取证核对。

    参数
    ----
    wheels: 至多四枚字轮，下标 0 为最低位。
    impressions: 按先后收集的印记，元素可为 Impression 或等长的序列（None=不可读）。
    gaps: 与相邻印记一一对应的遗漏张数；每项为非负整数或若干候选整数。
    replacements: 更换字轮记录，after 指明发生在哪枚印记之后，None 表示首枚之前。
    query: 计次查询的两枚印记下标 (a, b)，a<=b；默认 (0, 最后一枚)。

    返回
    ----
    CheckResult；记录不相容时 consistent=False 且不抛异常，
    可调用 raise_if_inconsistent() 转为 InconsistentRecordError。
    """
    wheels = tuple(wheels)
    if not 1 <= len(wheels) <= 4:
        raise InvalidInputError("本核对器仅支持 1 至 4 枚字轮的小实例")
    if any(not isinstance(w, Wheel) for w in wheels):
        raise InvalidInputError("wheels 的元素必须是 Wheel")

    norm_impressions = []
    for imp in impressions:
        if isinstance(imp, Impression):
            norm_impressions.append(imp)
        elif imp is None:  # 裸 None 表示整枚印记各字位均无法辨认，宽度稍后校验
            norm_impressions.append(Impression((None,) * len(wheels)))
        else:
            norm_impressions.append(Impression(tuple(imp)))
    if not norm_impressions:
        raise InvalidInputError("至少需要一枚印记")
    width = len(wheels)
    for i, imp in enumerate(norm_impressions):
        if imp.width != width:
            raise InvalidInputError(
                f"第 {i} 枚印记宽度 {imp.width} 与字轮数 {width} 不一致"
            )
        for j, mark in enumerate(imp.marks):
            if mark is not None and mark not in wheels[j].ring:
                raise InvalidInputError(
                    f"第 {i} 枚印记第 {j} 位字符 {mark!r} 不在对应字轮环上"
                )

    m = len(norm_impressions)
    gap_choices = _normalize_gaps(gaps, m)

    reps_by_interval: dict = {i: [] for i in range(m)}
    for rep in replacements:
        if not isinstance(rep, Replacement):
            raise InvalidInputError("replacements 的元素必须是 Replacement")
        for idx in rep.reset:
            if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < width:
                raise InvalidInputError(f"更换记录字轮下标越界: {idx!r}")
            if rep.reset[idx] not in wheels[idx].ring:
                raise InvalidInputError(
                    f"更换字符 {rep.reset[idx]!r} 不在第 {idx} 枚字轮环上"
                )
        after = rep.after
        if after is None:
            reps_by_interval[0].append(rep)  # 首枚印记之前
        else:
            if not isinstance(after, int) or isinstance(after, bool) or not 0 <= after < m - 1:
                raise InvalidInputError(
                    f"更换记录 after={after!r} 越界，合法范围为 None 或 0..{m - 2}"
                )
            reps_by_interval[after + 1].append(rep)
    # 同一间隔内保持用户给出的先后顺序；首枚之前的更换排在最前。
    before_first = reps_by_interval[0]
    interval_reps = [[] for _ in range(m)]
    interval_reps[0] = before_first
    for i in range(1, m):
        interval_reps[i] = reps_by_interval[i]

    if query is None:
        query = (0, m - 1)
    a, b = query
    if not (isinstance(a, int) and isinstance(b, int)) or isinstance(a, bool) or isinstance(b, bool):
        raise InvalidInputError("query 必须是两个整数下标")
    if not 0 <= a <= b < m:
        raise InvalidInputError(f"query={query!r} 越界，要求 0 <= a <= b < {m}")

    universe = tuple(itertools.product(*(range(w.size) for w in wheels)))

    def reach_through(state: tuple, interval: int) -> set:
        """state 经过 interval 这一间隔（压印+更换）后可能到达的全部状态。"""
        dest = set()
        for g in gap_choices[interval - 1]:
            moved = advance(wheels, state, g + 1)
            dest.add(_apply_replacements(wheels, moved, interval_reps[interval]))
        return dest

    # ---- 前向可达：prefix[i] = 到第 i 枚印记为止全部约束下可达的状态 ----
    prefix = [set() for _ in range(m)]
    first = set(universe)
    first = {_apply_replacements(wheels, s, interval_reps[0]) for s in first}
    prefix[0] = {s for s in first if _matches(s, wheels, norm_impressions[0])}
    for i in range(1, m):
        reachable = set()
        for state in prefix[i - 1]:
            for nxt in reach_through(state, i):
                if _matches(nxt, wheels, norm_impressions[i]):
                    reachable.add(nxt)
        prefix[i] = reachable

    # ---- 反向过滤：feasible[i] = 同时能接上后续全部约束的状态 ----
    feasible = [set() for _ in range(m)]
    feasible[-1] = set(prefix[-1])
    for i in range(m - 2, -1, -1):
        keep = set()
        for state in prefix[i]:
            if reach_through(state, i + 1) & feasible[i + 1]:
                keep.add(state)
        feasible[i] = keep

    if any(len(states) == 0 for states in feasible):
        return CheckResult(consistent=False, query=(a, b), wheels=wheels)

    determined = []
    possibilities = []
    for i in range(m):
        det_row = []
        poss_row = []
        for j in range(width):
            # 先对“字轮下标”去重排序，再映射成字符；
            # 不能对字符去重后反查 index，因为不同字轮的环可能含有相同字符。
            idxs = sorted({state[j] for state in feasible[i]})
            chars = tuple(wheels[j].ring[x] for x in idxs)
            poss_row.append(chars)
            det_row.append(chars[0] if len(chars) == 1 else None)
        determined.append(det_row)
        possibilities.append(poss_row)

    # ---- 指定两枚印记之间可能的实际压印次数（前进次数总和）----
    # 每一步只允许落在对应印记的全局可行集内，保证计的都是全局可行轨道的前缀。
    tracks = {(state, 0) for state in feasible[a]}
    for i in range(a, b):
        nxt = set()
        for state, total in tracks:
            for g in gap_choices[i]:
                moved = advance(wheels, state, g + 1)
                moved = _apply_replacements(wheels, moved, interval_reps[i + 1])
                if moved in feasible[i + 1]:
                    nxt.add((moved, total + g + 1))
        tracks = nxt
    counts = tuple(sorted({total for _, total in tracks}))

    return CheckResult(
        consistent=True,
        determined=determined,
        possibilities=possibilities,
        possible_impression_counts=counts,
        query=(a, b),
        wheels=wheels,
    )
