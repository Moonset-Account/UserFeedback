"""走纸匹配核心算法。

思路
----
设小票上自上而下的标记依次为 ``m_0, m_1, ...``，每个标记对应（或在标记
缺失时跳过）会话中的某个打点事件。沿走纸电机步数积分，事件 ``e`` 的纸面
位置为 ``s(e) * d``（``s(e)`` 为累计步数，``d`` 为全纸共用的每步位移）。

一次候选对应需要同时满足：

1. **顺序**：标记自上而下，被放置标记对应事件的累计步数严格递增
   （``s`` 相等意味着压在同一物理位置，不能承载两个不同标记）；
   行号只表示打印发生顺序，回退时允许不单调。
2. **距离**：对任意两端都已放置的约束 ``(i, j, L)``，有
   ``L = (s_j - s_i) * d``，即该约束反推出的步距
   ``d = L / (s_j - s_i)`` 必须与所有其他约束反推值相容。
3. **步距区间**：相容后的公共 ``d`` 必须落在 ``[step_min, step_max]``。
4. 可选标记（``required=False``，对应残缺小票上缺失的标记）允许整体
   跳过，被跳过标记参与的约束自动失效；必选标记必须全部放置。会话中
   未被选中的打点事件直接跳过，因此首尾裁掉多少行都不受限制——匹配只
   要求事件序列中的一个（按步数有序的）子序列。

实现上用 DFS 按标记顺序决定“跳过（仅可选标记）/放置到哪个事件”，用分数
（``Fraction``）精确维护当前可行的 ``d`` 区间，每加入一个对应就与相关约束
反推的比值做区间交，不可行立即剪枝；所有可行解都会保留，不会只返回第一个。
证据规模（标记数、约束数）通常很小，区间交剪枝足以控制枚举量。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable

from .model import PrintEvent, PrintSession, ReceiptEvidence


def _strict_integer_floor(bound: Fraction) -> int:
    """返回严格大于 ``bound`` 的最小整数（``n > bound``）。"""
    return math.floor(bound) + 1


def _as_fraction(value: int | float | Fraction) -> Fraction:
    """把数值（含 float）精确转成 ``Fraction``，bool 被显式拒绝。"""
    if isinstance(value, bool):
        raise TypeError("布尔值不是合法的距离/步距")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(value)
    raise TypeError(f"无法把 {type(value).__name__} 转为分数")


@dataclass(frozen=True)
class Assignment:
    """单个标记到打点行的对应关系。"""

    marker_index: int
    marker_id: str
    line: int
    steps: int


@dataclass(frozen=True)
class ConstraintCheck:
    """一条间距约束在某个候选解中的复核明细。"""

    left_marker: str
    right_marker: str
    paper_distance: Fraction
    step_delta: int
    implied_step: Fraction

    @property
    def residual(self) -> Fraction:
        """纸面距离与按步距复算距离之差；精确相容时为 0。"""
        return self.paper_distance - self.implied_step * self.step_delta


@dataclass(frozen=True)
class SessionMatch:
    """单个打印会话上的一个完整可行解。"""

    session_id: str
    assignments: tuple[Assignment, ...]
    step_per_move: Fraction
    """该解采用的每步位移（可行区间内的一个可复算取值）。"""
    feasible_step_min: Fraction
    """所有约束反推步距与给定区间相交后的精确下界。"""
    feasible_step_max: Fraction
    """精确上界。"""
    checks: tuple[ConstraintCheck, ...]
    uses_backfeed: bool
    """标记对应到的行号不按纸面顺序单调时，说明解释依赖回退叠印。"""

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的字典（分数同时给出浮点与分子/分母）。"""
        return {
            "session_id": self.session_id,
            "uses_backfeed": self.uses_backfeed,
            "step_per_move": {
                "value": float(self.step_per_move),
                "numerator": self.step_per_move.numerator,
                "denominator": self.step_per_move.denominator,
            },
            "feasible_step_range": {
                "min": float(self.feasible_step_min),
                "max": float(self.feasible_step_max),
            },
            "assignments": [
                {
                    "marker_index": a.marker_index,
                    "marker_id": a.marker_id,
                    "line": a.line,
                    "cumulative_steps": a.steps,
                    "paper_position": float(a.steps * self.step_per_move),
                }
                for a in self.assignments
            ],
            "checks": [
                {
                    "left_marker": c.left_marker,
                    "right_marker": c.right_marker,
                    "paper_distance": float(c.paper_distance),
                    "step_delta": c.step_delta,
                    "implied_step_per_move": float(c.implied_step),
                }
                for c in self.checks
            ],
        }


@dataclass(frozen=True)
class MatchResult:
    """整份证据在全部会话上的匹配结果。"""

    step_min: Fraction
    step_max: Fraction
    sessions: tuple[SessionMatch, ...]

    def to_dict(self) -> dict:
        return {
            "step_range": {
                "min": float(self.step_min),
                "max": float(self.step_max),
            },
            "matched_sessions": [match.to_dict() for match in self.sessions],
        }


def _build_constraint_index(
    evidence: ReceiptEvidence,
) -> dict[int, tuple[tuple[int, Fraction], ...]]:
    """``right_marker_index -> ((left_marker_index, 距离分数), ...)``。"""
    index: dict[int, list[tuple[int, Fraction]]] = {}
    for constraint in evidence.constraints:
        index.setdefault(constraint.right, []).append(
            (constraint.left, _as_fraction(constraint.distance))
        )
    return {right: tuple(entries) for right, entries in index.items()}


def match_session(
    session: PrintSession,
    evidence: ReceiptEvidence,
) -> tuple[SessionMatch, ...]:
    """在单个打印会话中枚举所有能解释证据的可行对应。

    返回的每个 :class:`SessionMatch` 都是一组可独立复算的行对应与步距；
    若会话无法解释证据则返回空元组。
    """
    if not isinstance(session, PrintSession):
        raise TypeError("session 必须是 PrintSession")
    if not isinstance(evidence, ReceiptEvidence):
        raise TypeError("evidence 必须是 ReceiptEvidence")

    step_min = _as_fraction(evidence.step_min)
    step_max = _as_fraction(evidence.step_max)
    constraints_by_right = _build_constraint_index(evidence)
    markers = evidence.markers
    events = session.events

    # 去重：同一个“标记 -> 行号（-1 表示跳过）”的对应只保留一份，
    # 其可行 d 区间由约束唯一确定。
    seen_signatures: set[tuple[int, ...]] = set()
    solutions: list[SessionMatch] = []

    # chosen[i] 存放标记 i 放置到的事件；可选标记跳过时为 None。
    chosen: list[PrintEvent | None] = []

    # 回退场景下事件的累计步数不单调，按累计步数重排得到一份“纸面顺序”
    # 视图用于安全剪枝；放置的硬判据仍是累计步数严格递增，与行号无关。
    events_by_steps = sorted(events, key=lambda event: event.steps)

    def emit(low: Fraction, high: Fraction) -> None:
        signature = tuple(
            -1 if event is None else event.line for event in chosen
        )
        if signature in seen_signatures:
            return

        placements = [
            (idx, event)
            for idx, event in enumerate(chosen)
            if event is not None
        ]

        checks: list[ConstraintCheck] = []
        for right_idx, right_event in placements:
            for left_idx, distance in constraints_by_right.get(right_idx, ()):
                left_event = chosen[left_idx]
                if left_event is None:
                    # 左端标记被跳过，该约束随标记一起失效。
                    continue
                step_delta = right_event.steps - left_event.steps
                implied = distance / step_delta
                checks.append(
                    ConstraintCheck(
                        left_marker=markers[left_idx].marker_id,
                        right_marker=markers[right_idx].marker_id,
                        paper_distance=distance,
                        step_delta=step_delta,
                        implied_step=implied,
                    )
                )

        if not checks:
            # 没有任何一条间距约束两端都在，步距完全不受证据约束，
            # 这种“对应”不可复算，不予采信。
            return

        seen_signatures.add(signature)
        assignments = tuple(
            Assignment(
                marker_index=idx,
                marker_id=markers[idx].marker_id,
                line=event.line,
                steps=event.steps,
            )
            for idx, event in placements
        )
        chosen_step = low if low == high else (low + high) / 2
        uses_backfeed = any(
            later.line <= earlier.line
            for earlier, later in zip(assignments, assignments[1:])
        )
        solutions.append(
            SessionMatch(
                session_id=session.session_id,
                assignments=assignments,
                step_per_move=chosen_step,
                feasible_step_min=low,
                feasible_step_max=high,
                checks=tuple(checks),
                uses_backfeed=uses_backfeed,
            )
        )

    def dfs(
        marker_idx: int,
        previous_steps: int | None,
        low: Fraction,
        high: Fraction,
    ) -> None:
        if marker_idx == len(markers):
            emit(low, high)
            return

        # 分支一：可选标记整体跳过（不消耗打点事件）。
        if not markers[marker_idx].required:
            chosen.append(None)
            dfs(marker_idx + 1, previous_steps, low, high)
            chosen.pop()

        # 分支二：把当前标记放置到某个累计步数严格更大的事件上。
        # 注意不能用事件下标/行号做剪枝：回退时后打印的行可能落在更靠上
        # 的纸面，纸面有序的标记完全可能对应更早打印的行；唯一的硬判据是
        # 累计步数严格递增。同一事件也不可能被两个标记复用——步数严格
        # 递增天然排除了它。
        placed_related_lefts = [
            (left_idx, distance)
            for left_idx, distance in constraints_by_right.get(
                marker_idx, ()
            )
            if left_idx < len(chosen) and chosen[left_idx] is not None
        ]
        # 对每条已落地的左端约束，右端事件步数必须满足
        # distance/(s-s_left) <= 全局步距上限，即
        # s >= s_left + distance/step_max。注意这里只能用全局固定的
        # step_max：当前 [low, high] 还会被本标记即将加入的约束收窄，
        # 用收窄后的 high 反推会误删可行事件。事件步数为整数，下界取
        # 严格大于它的最小整数；再与“严格大于上一个标记步数”的顺序
        # 要求合并。事件按累计步数排序，达不到下界即可整体跳过。
        floor: Fraction | None = None
        if previous_steps is not None:
            floor = Fraction(previous_steps)
        for left_idx, distance in placed_related_lefts:
            bound = (
                Fraction(chosen[left_idx].steps) + distance / step_max
            )
            floor = bound if floor is None else max(floor, bound)
        min_acceptable_steps = (
            None if floor is None else _strict_integer_floor(floor)
        )

        for event in events_by_steps:
            if (
                min_acceptable_steps is not None
                and event.steps < min_acceptable_steps
            ):
                continue

            new_low, new_high = low, high
            feasible = True
            for left_idx, distance in placed_related_lefts:
                left_event = chosen[left_idx]
                step_delta = event.steps - left_event.steps
                implied = distance / step_delta  # step_delta > 0
                if implied < new_low or implied > new_high:
                    feasible = False
                    break
                new_low = max(new_low, implied)
                new_high = min(new_high, implied)

            if not feasible:
                continue

            chosen.append(event)
            dfs(marker_idx + 1, event.steps, new_low, new_high)
            chosen.pop()

    dfs(0, None, step_min, step_max)

    solutions.sort(
        key=lambda match: (
            tuple(a.line for a in match.assignments),
            match.feasible_step_min,
        )
    )
    return tuple(solutions)


def match_evidence(
    evidence: ReceiptEvidence,
    sessions: Iterable[PrintSession],
) -> MatchResult:
    """对保全包中的全部会话运行匹配，保留所有存在可行解的会话。

    结果中的会话按 ``session_id`` 排序，会话内的多个候选解按行对应排序，
    保证同一输入下输出完全确定、可复算。
    """
    if not isinstance(evidence, ReceiptEvidence):
        raise TypeError("evidence 必须是 ReceiptEvidence")
    session_list = list(sessions)
    for session in session_list:
        if not isinstance(session, PrintSession):
            raise TypeError("sessions 中的元素必须是 PrintSession")

    matches: list[SessionMatch] = []
    for session in session_list:
        matches.extend(match_session(session, evidence))

    matches.sort(key=lambda match: match.session_id)
    return MatchResult(
        step_min=_as_fraction(evidence.step_min),
        step_max=_as_fraction(evidence.step_max),
        sessions=tuple(matches),
    )
