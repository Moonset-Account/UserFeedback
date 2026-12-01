"""抽象打字机：状态表示、单步推进与完整回放。

语义（与题面逐条对应）
======================
1. 初始纸格全空白，字车位于 ``problem.start_column``，两条带计数均为 0。
2. **退格** :class:`Backspace`：只把字车左移一列；不碰纸、不推进任何带。
3. **正常击打** :class:`Strike`：
   - 在当前纸格叠放该字模点阵（成为该格最新的一层印迹）；
   - 色带推进一格，并在色带当前格留下该字模的击打印迹；
   - 字车自动右移一列。
4. **纠错** :class:`Correct`：
   - 独立纠错带推进一格；
   - 只提走当前纸格“最近一次仍在的同字模印迹”（按叠放时间取最新且
     尚未被提走、字模标识相同的一层）；
   - 被提起的字模写入纠错带当前格；当前格没有同字模在印时，纠错带
     依然推进但不留可辨认印迹（无效纠错）；
   - **绝不修改色带**：色带上的击打印迹仍然保留；
   - 字车不动。
5. 提走一层后，该层点阵消失，其下方更旧、未被提走的笔画重新可见。
6. 落点/字车列必须在移纸范围 ``[col_min, col_max]`` 内。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from .model import (
    Action,
    Backspace,
    Correct,
    Dot,
    GlyphId,
    Problem,
    Strike,
)

# ---------------------------------------------------------------------------
# 失败原因标签（供求解器统计“为什么不相容”）
# ---------------------------------------------------------------------------
ERR_OUT_OF_RANGE = "column_outside_move_range"
ERR_UNKNOWN_GLYPH = "unknown_glyph"
ERR_RIBBON_MISMATCH = "ribbon_observation_mismatch"
ERR_CORRECTION_MISMATCH = "correction_observation_mismatch"
ERR_PAPER_MISMATCH = "paper_observation_mismatch"
ERR_BAD_ACTION = "action_not_in_step_candidates"


@dataclass(frozen=True)
class Layer:
    """纸格上的一层字模印迹。

    ``serial`` 是全局叠放序号（按击打先后递增），用于“最近一次”判定；
    ``alive=False`` 表示该层已被纠错提起。
    """

    serial: int
    glyph: GlyphId
    alive: bool = True


@dataclass(frozen=True)
class State:
    """机器的不可变快照（求解器在其上做增量拷贝）。"""

    carriage: int
    strike_count: int
    correction_count: int
    next_serial: int
    #: 列 -> 该格按叠放顺序排列的印迹层（含已提起的墓碑层）。
    paper: Dict[int, Tuple[Layer, ...]]
    #: 色带格序号 -> 击打留下的字模标识（只增不改）。
    ribbon: Dict[int, GlyphId]
    #: 纠错带格序号 -> 被提起字模标识；只记录真正提起印迹的格。
    correction_tape: Dict[int, GlyphId]


def initial_state(problem: Problem) -> State:
    """构造题面规定的初始空白状态。"""
    return State(
        carriage=problem.start_column,
        strike_count=0,
        correction_count=0,
        next_serial=0,
        paper={},
        ribbon={},
        correction_tape={},
    )


# ---------------------------------------------------------------------------
# 观察计算
# ---------------------------------------------------------------------------
def visible_dots(state: State, problem: Problem, column: int) -> FrozenSet[Dot]:
    """某纸格当前可见点阵：所有仍在（alive）印迹点阵的并集。"""
    dots: set = set()
    for layer in state.paper.get(column, ()):  # type: ignore[assignment]
        if layer.alive:
            dots |= problem.glyph_dots(layer.glyph)
    return frozenset(dots)


def ever_struck(state: State, column: int, glyph: GlyphId) -> bool:
    """该格是否曾经打过指定字模（含后来被纠错提起的层）。"""
    return any(
        layer.glyph == glyph for layer in state.paper.get(column, ())  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# 单步推进
# ---------------------------------------------------------------------------
def _in_range(problem: Problem, column: int) -> bool:
    return problem.col_min <= column <= problem.col_max


def advance(
    problem: Problem,
    state: State,
    step_index: int,
    action: Action,
) -> Tuple[Optional[State], Optional[str]]:
    """从 ``state`` 执行第 ``step_index`` 步的 ``action``。

    返回 ``(新状态, None)`` 表示成功；``(None, 原因标签)`` 表示该动作
    在当前状态下不相容（越界、未知字模或与带上观察冲突）。
    """
    if action not in problem.step_candidates[step_index]:
        return None, ERR_BAD_ACTION

    if isinstance(action, Backspace):
        new_carriage = state.carriage - 1
        if not _in_range(problem, new_carriage):
            return None, ERR_OUT_OF_RANGE
        return (
            State(
                carriage=new_carriage,
                strike_count=state.strike_count,
                correction_count=state.correction_count,
                next_serial=state.next_serial,
                paper=state.paper,
                ribbon=state.ribbon,
                correction_tape=state.correction_tape,
            ),
            None,
        )

    if isinstance(action, Strike):
        glyph = action.glyph
        if glyph not in problem.glyphs:
            return None, ERR_UNKNOWN_GLYPH
        column = state.carriage
        if not _in_range(problem, column):
            return None, ERR_OUT_OF_RANGE

        # 色带在当前击打计数格写入字模（只增不改；观察一致性由求解器
        # 结合全局偏移统一判定，机器层保持纯粹的机械语义）。
        ribbon_index = state.strike_count
        new_ribbon = dict(state.ribbon)
        new_ribbon[ribbon_index] = glyph

        new_paper = dict(state.paper)
        layers = list(new_paper.get(column, ()))
        layers.append(Layer(serial=state.next_serial, glyph=glyph, alive=True))
        new_paper[column] = tuple(layers)

        # 击打后字车自动右移一列；新列同样必须在移纸范围内。
        new_carriage = column + 1
        if not _in_range(problem, new_carriage):
            return None, ERR_OUT_OF_RANGE

        return (
            State(
                carriage=new_carriage,
                strike_count=state.strike_count + 1,
                correction_count=state.correction_count,
                next_serial=state.next_serial + 1,
                paper=new_paper,
                ribbon=new_ribbon,
                correction_tape=state.correction_tape,
            ),
            None,
        )

    if isinstance(action, Correct):
        glyph = action.glyph
        if glyph not in problem.glyphs:
            return None, ERR_UNKNOWN_GLYPH
        column = state.carriage
        if not _in_range(problem, column):
            return None, ERR_OUT_OF_RANGE

        correction_index = state.correction_count
        layers = list(state.paper.get(column, ()))
        target_pos = None
        # 最近一次仍在的同字模印迹：从最新层往回找。
        for pos in range(len(layers) - 1, -1, -1):
            layer = layers[pos]
            if layer.alive and layer.glyph == glyph:
                target_pos = pos
                break

        new_correction_tape = state.correction_tape
        new_paper = state.paper
        if target_pos is not None:
            target = layers[target_pos]
            # 纠错带只记录真正提起的字模；无效纠错不留可辨认印迹。
            taped = dict(state.correction_tape)
            taped[correction_index] = target.glyph
            new_correction_tape = taped
            layers[target_pos] = Layer(
                serial=target.serial, glyph=target.glyph, alive=False
            )
            new_paper = dict(state.paper)
            new_paper[column] = tuple(layers)

        return (
            State(
                carriage=state.carriage,  # 纠错不移动字车
                strike_count=state.strike_count,
                correction_count=state.correction_count + 1,
                next_serial=state.next_serial,
                paper=new_paper,
                ribbon=state.ribbon,  # 绝不连带抹去色带证据
                correction_tape=new_correction_tape,
            ),
            None,
        )

    return None, ERR_BAD_ACTION


# ---------------------------------------------------------------------------
# 回放
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class StepTrace:
    """单步回放证据。"""

    step_index: int
    action: Action
    carriage_before: int
    carriage_after: int
    column: Optional[int]
    ribbon_index: Optional[int]
    correction_index: Optional[int]
    lifted_glyph: Optional[GlyphId]
    effective_correction: bool


@dataclass
class Replay:
    """一条动作历史的完整可复演结果。"""

    actions: Tuple[Action, ...]
    final_state: State
    traces: List[StepTrace] = field(default_factory=list)
    error: Optional[str] = None

    def visible_at(self, problem: Problem, column: int) -> FrozenSet[Dot]:
        return visible_dots(self.final_state, problem, column)

    def ever_struck(self, column: int, glyph: GlyphId) -> bool:
        return ever_struck(self.final_state, column, glyph)


def replay(problem: Problem, actions: Sequence[Action]) -> Replay:
    """从初始空白状态逐步回放 ``actions``，返回完整轨迹。

    遇到越界/未知字模/候选非法时提前停止，并在 ``Replay.error`` 给出
    原因标签；观察（纸带/两带偏移）一致性不在此检查，由求解器负责。
    """
    state = initial_state(problem)
    traces: List[StepTrace] = []
    for step_index, action in enumerate(actions):
        before = state.carriage
        ribbon_index = state.strike_count if isinstance(action, Strike) else None
        correction_index = (
            state.correction_count if isinstance(action, Correct) else None
        )
        column = (
            state.carriage
            if isinstance(action, (Strike, Correct))
            else None
        )
        lifted: Optional[GlyphId] = None
        effective = False
        if isinstance(action, Correct):
            for layer in reversed(state.paper.get(state.carriage, ())):
                if layer.alive and layer.glyph == action.glyph:
                    lifted = layer.glyph
                    effective = True
                    break

        new_state, error = advance(problem, state, step_index, action)
        if error is not None:
            return Replay(
                actions=tuple(actions),
                final_state=state,
                traces=traces,
                error=error,
            )
        traces.append(
            StepTrace(
                step_index=step_index,
                action=action,
                carriage_before=before,
                carriage_after=new_state.carriage,
                column=column,
                ribbon_index=ribbon_index,
                correction_index=correction_index,
                lifted_glyph=lifted,
                effective_correction=effective,
            )
        )
        state = new_state
    return Replay(actions=tuple(actions), final_state=state, traces=traces)
