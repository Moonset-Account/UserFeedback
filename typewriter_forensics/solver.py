"""相容动作历史枚举与取证判定。

求解流程
========
1. **结构校验**：输入本身矛盾（候选为空、未知字模、越界列、非法偏移
   区间等）时直接单列为矛盾，不进入搜索。
2. **动作枚举**：按步在候选集上深度优先，调用 :mod:`machine` 的机械
   语义推进，越界/非法路径就地剪枝。
3. **观察匹配**（在每条完整历史的终态上）：
   - 色带、纠错带分别在各自给定的偏移范围内枚举**一个全局起始偏移**，
     观察到的每个带格必须与对应序号的印迹字模逐格相等；
   - 纸面观察必须与各列最终可见点阵逐点相等。
4. **询问判定**：在所有相容历史上统计“该格曾打该字模”（含已被纠错
   提起的层）：全部满足=必然，全部不满足=不可能，兼有=可能。
5. **证据**：每个结论附一条可由 :func:`typewriter_forensics.machine.replay`
   独立复演的动作历史、采用的偏移对与终态可见点阵。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .machine import (
    ERR_BAD_ACTION,
    ERR_CORRECTION_MISMATCH,
    ERR_OUT_OF_RANGE,
    ERR_PAPER_MISMATCH,
    ERR_RIBBON_MISMATCH,
    ERR_UNKNOWN_GLYPH,
    Replay,
    State,
    advance,
    ever_struck,
    initial_state,
    replay,
    visible_dots,
)
from .model import (
    Action,
    Backspace,
    Correct,
    GlyphId,
    Problem,
    Strike,
)

# ---------------------------------------------------------------------------
# 结论常量
# ---------------------------------------------------------------------------
NECESSARY = "necessary"
POSSIBLE = "possible"
IMPOSSIBLE = "impossible"
CONTRADICTION = "contradiction"

# 结构矛盾代码
C_EMPTY_CANDIDATES = "empty_step_candidates"
C_DUPLICATE_GLYPH = "duplicate_glyph_name"
C_UNKNOWN_GLYPH_ACTION = "unknown_glyph_in_action"
C_UNKNOWN_GLYPH_QUERY = "unknown_glyph_in_query"
C_UNKNOWN_GLYPH_RIBBON = "unknown_glyph_in_ribbon_observation"
C_UNKNOWN_GLYPH_CORRECTION = "unknown_glyph_in_correction_observation"
C_INVALID_MOVE_RANGE = "invalid_move_range"
C_START_OUT_OF_RANGE = "start_column_out_of_range"
C_PAPER_COLUMN_OUT_OF_RANGE = "paper_observation_column_out_of_range"
C_QUERY_COLUMN_OUT_OF_RANGE = "query_column_out_of_range"
C_INVALID_RIBBON_OFFSET = "invalid_ribbon_offset_range"
C_INVALID_CORRECTION_OFFSET = "invalid_correction_offset_range"
C_EMPTY_OBSERVATION_WITH_OFFSET = "offset_range_without_observation"

# 搜索层矛盾代码（所有路径都过不了观察/机械约束）
S_NO_RIBBON_OFFSET = "no_ribbon_offset_matches"
S_NO_CORRECTION_OFFSET = "no_correction_offset_matches"
S_PAPER_MISMATCH = "paper_observation_mismatch_on_all_paths"
S_ALL_PATHS_INVALID = "all_paths_mechanically_invalid"


@dataclass(frozen=True)
class Contradiction:
    """一条输入矛盾：机器可读代码 + 人类可读说明 + 定位信息。"""

    code: str
    message: str
    detail: Any = None


@dataclass(frozen=True)
class Witness:
    """可复演证据。"""

    actions: Tuple[Action, ...]
    ribbon_offset: Optional[int]
    correction_offset: Optional[int]
    replay: Replay
    final_visible: Dict[int, FrozenSet[tuple]]
    ever_struck_map: Dict[Tuple[int, GlyphId], bool]


@dataclass(frozen=True)
class QueryVerdict:
    """单个询问的三态结论与双向证据。"""

    column: int
    glyph: GlyphId
    verdict: str
    yes_witness: Optional[Witness] = None
    no_witness: Optional[Witness] = None


@dataclass
class SolveResult:
    """求解结果。"""

    status: str
    queries: Tuple[QueryVerdict, ...] = ()
    contradictions: Tuple[Contradiction, ...] = ()
    compatible_histories: Tuple[Tuple[Action, ...], ...] = ()
    witnesses: Tuple[Witness, ...] = ()
    failure_reasons: Tuple[Tuple[str, int], ...] = ()

    @property
    def is_contradiction(self) -> bool:
        return self.status == CONTRADICTION

    def verdict_of(self, column: int, glyph: GlyphId) -> Optional[str]:
        for q in self.queries:
            if q.column == column and q.glyph == glyph:
                return q.verdict
        return None


# ---------------------------------------------------------------------------
# 结构校验
# ---------------------------------------------------------------------------
def _validate(problem: Problem) -> List[Contradiction]:
    errors: List[Contradiction] = []

    # 字模表重复标识（构造时 dict 已去重，冲突留痕在 problem 上）
    if problem.duplicate_glyph_names:
        errors.append(
            Contradiction(
                C_DUPLICATE_GLYPH,
                "字模表存在重复标识",
                tuple(problem.duplicate_glyph_names),
            )
        )

    # 移纸范围与起始列
    cmin, cmax = problem.move_range
    if cmin > cmax:
        errors.append(
            Contradiction(C_INVALID_MOVE_RANGE, "移纸范围下界大于上界", problem.move_range)
        )
    else:
        if not (cmin <= problem.start_column <= cmax):
            errors.append(
                Contradiction(
                    C_START_OUT_OF_RANGE,
                    "初始字车列不在移纸范围内",
                    {"start": problem.start_column, "range": problem.move_range},
                )
            )

    # 每步候选非空
    for t, candidates in enumerate(problem.step_candidates):
        if len(candidates) == 0:
            errors.append(
                Contradiction(C_EMPTY_CANDIDATES, f"第 {t} 步键位候选为空", t)
            )

    # 动作中的未知字模
    for t, candidates in enumerate(problem.step_candidates):
        for action in candidates:
            if isinstance(action, (Strike, Correct)) and action.glyph not in problem.glyphs:
                errors.append(
                    Contradiction(
                        C_UNKNOWN_GLYPH_ACTION,
                        f"第 {t} 步动作引用了未知字模 {action.glyph!r}",
                        {"step": t, "glyph": action.glyph},
                    )
                )

    # 询问列与字模
    for column, glyph in problem.queries:
        if not (cmin <= column <= cmax):
            errors.append(
                Contradiction(
                    C_QUERY_COLUMN_OUT_OF_RANGE,
                    f"询问列 {column} 超出移纸范围",
                    {"column": column, "range": problem.move_range},
                )
            )
        if glyph not in problem.glyphs:
            errors.append(
                Contradiction(
                    C_UNKNOWN_GLYPH_QUERY,
                    f"询问引用了未知字模 {glyph!r}",
                    {"column": column, "glyph": glyph},
                )
            )

    # 纸面观察列
    for obs in problem.paper_observations:
        if not (cmin <= obs.column <= cmax):
            errors.append(
                Contradiction(
                    C_PAPER_COLUMN_OUT_OF_RANGE,
                    f"纸面观察列 {obs.column} 超出移纸范围",
                    {"column": obs.column, "range": problem.move_range},
                )
            )

    # 偏移区间
    rlo, rhi = problem.ribbon_offset_range
    if rlo > rhi:
        errors.append(
            Contradiction(C_INVALID_RIBBON_OFFSET, "色带偏移区间下界大于上界", problem.ribbon_offset_range)
        )
    clo, chi = problem.correction_offset_range
    if clo > chi:
        errors.append(
            Contradiction(
                C_INVALID_CORRECTION_OFFSET,
                "纠错带偏移区间下界大于上界",
                problem.correction_offset_range,
            )
        )

    # 带观察中的未知字模
    if problem.ribbon_observation is not None:
        for k, glyph in enumerate(problem.ribbon_observation.cells):
            if glyph not in problem.glyphs:
                errors.append(
                    Contradiction(
                        C_UNKNOWN_GLYPH_RIBBON,
                        f"色带观察第 {k} 格是未知字模 {glyph!r}",
                        {"index": k, "glyph": glyph},
                    )
                )
    if problem.correction_observation is not None:
        for k, glyph in enumerate(problem.correction_observation.cells):
            if glyph not in problem.glyphs:
                errors.append(
                    Contradiction(
                        C_UNKNOWN_GLYPH_CORRECTION,
                        f"纠错带观察第 {k} 格是未知字模 {glyph!r}",
                        {"index": k, "glyph": glyph},
                    )
                )

    return errors


# ---------------------------------------------------------------------------
# 带观察匹配（全局偏移，不能逐格另选）
# ---------------------------------------------------------------------------
def _matching_offsets(
    tape: Dict[int, GlyphId],
    observed_cells: Tuple[GlyphId, ...],
    offset_range: Tuple[int, int],
    tape_length: int,
) -> List[int]:
    """找出所有使带观察逐格吻合的全局起始偏移。

    带上第 ``k`` 个观察格必须命中带序号 ``offset + k``：该序号必须真实
    存在（落在本带已使用长度内）且字模标识相等。
    """
    lo, hi = offset_range
    matched: List[int] = []
    for offset in range(lo, hi + 1):
        ok = True
        for k, expected in enumerate(observed_cells):
            index = offset + k
            if index < 0 or index >= tape_length or tape.get(index) != expected:
                ok = False
                break
        if ok:
            matched.append(offset)
    return matched


# ---------------------------------------------------------------------------
# 证据构造
# ---------------------------------------------------------------------------
def _make_witness(
    problem: Problem,
    actions: Tuple[Action, ...],
    ribbon_offset: Optional[int],
    correction_offset: Optional[int],
) -> Witness:
    run = replay(problem, actions)
    if run.error is not None:  # 理论上不可达：相容历史必能完整回放
        raise RuntimeError(f"相容历史回放失败: {run.error}")
    final_visible = {
        obs.column: visible_dots(run.final_state, problem, obs.column)
        for obs in problem.paper_observations
    }
    ever_map = {
        (column, glyph): ever_struck(run.final_state, column, glyph)
        for column, glyph in problem.queries
    }
    return Witness(
        actions=actions,
        ribbon_offset=ribbon_offset,
        correction_offset=correction_offset,
        replay=run,
        final_visible=final_visible,
        ever_struck_map=ever_map,
    )


# ---------------------------------------------------------------------------
# 主求解
# ---------------------------------------------------------------------------
def solve(problem: Problem, max_histories: int = 100_000) -> SolveResult:
    """枚举所有相容动作历史并回答询问。

    ``max_histories`` 是相容历史的收集上限（仅为防御性资源限制）；
    达到上限时仍会保证询问结论正确（结论基于全部路径的 yes/no 统计，
    不依赖历史集合本身）。
    """
    structural = _validate(problem)
    if structural:
        return SolveResult(status=CONTRADICTION, contradictions=tuple(structural))

    failure_counter: Counter = Counter()
    histories: set = set()
    # 每条相容历史缓存一组可用偏移，供证据使用。
    history_offsets: Dict[Tuple[Action, ...], Tuple[Optional[int], Optional[int]]] = {}
    # 每个询问的 yes/no 代表历史。
    yes_history: Dict[int, Tuple[Action, ...]] = {}
    no_history: Dict[int, Tuple[Action, ...]] = {}
    yes_flags_total: List[bool] = [True] * len(problem.queries)
    no_flags_total: List[bool] = [True] * len(problem.queries)
    compatible_count = 0
    capped = False

    paper_obs = problem.paper_observation_map()
    ribbon_cells = (
        problem.ribbon_observation.cells if problem.ribbon_observation is not None else ()
    )
    correction_cells = (
        problem.correction_observation.cells
        if problem.correction_observation is not None
        else ()
    )

    def evaluate_leaf(state: State, actions: Tuple[Action, ...]) -> None:
        nonlocal compatible_count, capped
        # --- 色带偏移（全局唯一） ---
        if ribbon_cells:
            r_offsets = _matching_offsets(
                state.ribbon,
                ribbon_cells,
                problem.ribbon_offset_range,
                state.strike_count,
            )
            if not r_offsets:
                failure_counter[S_NO_RIBBON_OFFSET] += 1
                return
            ribbon_offset: Optional[int] = r_offsets[0]
        else:
            r_offsets = list(
                range(problem.ribbon_offset_range[0], problem.ribbon_offset_range[1] + 1)
            )
            ribbon_offset = r_offsets[0] if r_offsets else None

        # --- 纠错带偏移（独立的全局唯一） ---
        if correction_cells:
            c_offsets = _matching_offsets(
                state.correction_tape,
                correction_cells,
                problem.correction_offset_range,
                state.correction_count,
            )
            if not c_offsets:
                failure_counter[S_NO_CORRECTION_OFFSET] += 1
                return
            correction_offset: Optional[int] = c_offsets[0]
        else:
            c_offsets = list(
                range(
                    problem.correction_offset_range[0],
                    problem.correction_offset_range[1] + 1,
                )
            )
            correction_offset = c_offsets[0] if c_offsets else None

        # --- 纸面可见点阵逐点相等 ---
        for column, expected in paper_obs.items():
            if expected is None:
                continue
            if visible_dots(state, problem, column) != expected:
                failure_counter[S_PAPER_MISMATCH] += 1
                return

        # --- 相容历史 ---
        compatible_count += 1
        if actions not in history_offsets:
            history_offsets[actions] = (ribbon_offset, correction_offset)
            if len(histories) < max_histories:
                histories.add(actions)
            else:
                capped = True

        for qi, (column, glyph) in enumerate(problem.queries):
            struck = ever_struck(state, column, glyph)
            if struck:
                no_flags_total[qi] = False
                if qi not in yes_history:
                    yes_history[qi] = actions
            else:
                yes_flags_total[qi] = False
                if qi not in no_history:
                    no_history[qi] = actions

    def dfs(step: int, state: State, prefix: List[Action]) -> None:
        if step == problem.num_steps:
            evaluate_leaf(state, tuple(prefix))
            return
        for action in problem.step_candidates[step]:
            new_state, error = advance(problem, state, step, action)
            if error is not None:
                failure_counter[_map_advance_error(error)] += 1
                continue
            prefix.append(action)
            dfs(step + 1, new_state, prefix)
            prefix.pop()

    dfs(0, initial_state(problem), [])

    if compatible_count == 0:
        reasons = tuple(failure_counter.most_common())
        if not reasons:  # 零步且无观察时不应发生，兜底
            reasons = ((S_ALL_PATHS_INVALID, 1),)
        return SolveResult(
            status=CONTRADICTION,
            contradictions=(
                Contradiction(
                    "observations_unsatisfiable",
                    "不存在与纸带及两带观察相容的动作历史",
                    {"failure_reasons": reasons},
                ),
            ),
            failure_reasons=reasons,
        )

    # --- 询问三态 ---
    verdicts: List[QueryVerdict] = []
    witness_cache: Dict[Tuple[Action, ...], Witness] = {}

    def witness_for(actions: Tuple[Action, ...]) -> Witness:
        if actions not in witness_cache:
            ro, co = history_offsets[actions]
            witness_cache[actions] = _make_witness(problem, actions, ro, co)
        return witness_cache[actions]

    for qi, (column, glyph) in enumerate(problem.queries):
        if yes_flags_total[qi]:
            verdict = NECESSARY
        elif no_flags_total[qi]:
            verdict = IMPOSSIBLE
        else:
            verdict = POSSIBLE
        yw = witness_for(yes_history[qi]) if qi in yes_history else None
        nw = witness_for(no_history[qi]) if qi in no_history else None
        verdicts.append(
            QueryVerdict(column=column, glyph=glyph, verdict=verdict, yes_witness=yw, no_witness=nw)
        )

    ordered_histories = tuple(
        sorted(
            histories,
            key=lambda a: tuple(
                type(x).__name__ + str(getattr(x, "glyph", "")) for x in a
            ),
        )
    )
    witnesses = tuple(witness_for(h) for h in ordered_histories)

    return SolveResult(
        status="ok",
        queries=tuple(verdicts),
        compatible_histories=ordered_histories,
        witnesses=tuple(witness_cache.values()),
        failure_reasons=tuple(failure_counter.most_common()),
    )


def _map_advance_error(error: str) -> str:
    return {
        ERR_OUT_OF_RANGE: S_ALL_PATHS_INVALID,
        ERR_BAD_ACTION: S_ALL_PATHS_INVALID,
        ERR_UNKNOWN_GLYPH: S_ALL_PATHS_INVALID,
        ERR_RIBBON_MISMATCH: S_NO_RIBBON_OFFSET,
        ERR_CORRECTION_MISMATCH: S_NO_CORRECTION_OFFSET,
        ERR_PAPER_MISMATCH: S_PAPER_MISMATCH,
    }.get(error, S_ALL_PATHS_INVALID)
