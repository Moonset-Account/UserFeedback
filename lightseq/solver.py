"""约束求解：读出配置枚举 + 双灯整数区间配对。

建模（全部时刻以整数刻度为单位）：

* 帧 ``f`` 起点 ``s_f`` 取自 ``[start_lo, start_hi]`` 的整数；
  相邻帧只允许跨过整帧周期：``s_{f+1} = s_f + (dropped+1) * period``。
* 行 ``r`` 的曝光为半开区间 ``[s_f + offset_r, s_f + offset_r + E)``。
* 灯 ``x`` 亮一次，半开区间 ``[t_x, t_x + d_x)``，``t_x, d_x`` 均为整数。
* 亮行 ⇔ 至少一盏灯与曝光区间严格相交；暗行 ⇔ 两灯均不相交；遮挡行无约束。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    FrameSpec,
    Problem,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    row_offset_ticks,
)
from .trajectory import (
    Contradiction,
    FrameTrace,
    RowTrace,
    SolveResult,
    Trajectory,
)


@dataclass(frozen=True)
class _ReadoutConfig:
    modes: tuple[ReadoutMode, ...]
    frame_starts: tuple[tuple[int, ...], ...]


# --------------------------------------------------------------------------- #
# 第一阶段：读出配置（模式 + 帧起点）
# --------------------------------------------------------------------------- #

def _enumerate_frame_starts(seg: SegmentSpec) -> list[tuple[int, ...]]:
    """枚举一个片段内全部满足起点范围与掉帧跨距的帧起点序列。"""
    results: list[tuple[int, ...]] = []
    first = seg.frames[0]
    for s0 in range(first.start_lo_ticks, first.start_hi_ticks + 1):
        starts = [s0]
        prev = s0
        ok = True
        for frame in seg.frames[1:]:
            nxt = prev + (frame.dropped_before + 1) * seg.frame_period_ticks
            if not frame.start_lo_ticks <= nxt <= frame.start_hi_ticks:
                ok = False
                break
            starts.append(nxt)
            prev = nxt
        if ok:
            results.append(tuple(starts))
    return results


def _enumerate_readouts(problem: Problem) -> list[_ReadoutConfig]:
    seg_starts = [_enumerate_frame_starts(seg) for seg in problem.segments]
    if any(not sts for sts in seg_starts):
        return []

    configs: set[_ReadoutConfig] = set()
    allowed = problem.mode_switch_allowed_after
    n_seg = len(problem.segments)

    def rec(
        i: int,
        prev_mode: ReadoutMode | None,
        switched: bool,
        modes: list[ReadoutMode],
        starts_acc: list[tuple[int, ...]],
    ) -> None:
        if i == n_seg:
            configs.add(_ReadoutConfig(tuple(modes), tuple(starts_acc)))
            return
        seg = problem.segments[i]
        for mode in set(seg.mode_candidates):
            next_switched = switched
            if prev_mode is not None and mode != prev_mode:
                if switched or (i - 1) not in allowed:
                    continue  # 最多切换一次，且只能在被标记的片间空档
                next_switched = True
            for sts in seg_starts[i]:
                rec(
                    i + 1,
                    mode,
                    next_switched,
                    modes + [mode],
                    starts_acc + [sts],
                )

    rec(0, None, False, [], [])
    return sorted(
        configs,
        key=lambda c: tuple(
            (m.direction.value, m.step_ticks) for m in c.modes
        ),
    )


# --------------------------------------------------------------------------- #
# 第二阶段：给定读出配置，求解两灯区间
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class _ConstrainedRow:
    seg_idx: int
    frame_idx: int
    row: int
    exp_lo: int
    exp_hi: int
    state: RowState


def _all_exposure_rows(
    problem: Problem, cfg: _ReadoutConfig
) -> list[_ConstrainedRow]:
    n_rows = len(problem.segments[0].frames[0].row_states)
    out: list[_ConstrainedRow] = []
    for si, (seg, starts) in enumerate(zip(problem.segments, cfg.frame_starts)):
        mode = cfg.modes[si]
        for fi, (frame, fs) in enumerate(zip(seg.frames, starts)):
            for row, state in enumerate(frame.row_states):
                elo = fs + row_offset_ticks(mode, row, n_rows)
                out.append(
                    _ConstrainedRow(
                        si, fi, row, elo, elo + problem.exposure_ticks, state
                    )
                )
    return out


def _effective_horizon(
    problem: Problem, all_rows: list[_ConstrainedRow]
) -> tuple[int, int]:
    lo = min(r.exp_lo for r in all_rows)
    hi = max(r.exp_hi for r in all_rows)
    pad = max(
        problem.light_a.duration_lo_ticks,
        problem.light_b.duration_lo_ticks,
    )
    hlo = problem.horizon_lo_ticks
    hhi = problem.horizon_hi_ticks
    if hlo is None:
        hlo = lo - pad
    if hhi is None:
        hhi = hi + pad
    return hlo, hhi


def _light_candidates(
    spec,
    horizon_lo: int,
    horizon_hi: int,
    rows: list[_ConstrainedRow],
) -> dict[int, list[tuple[int, int]]]:
    """枚举一盏灯的可行候选：``起点 -> [(时长, 相交行位集), ...]``。

    单盏灯只需要：不与任何暗行相交。亮行由两灯联合覆盖，
    因此这里不要求单灯覆盖亮行（配对阶段检查位集并集）。
    同一基线下保留位集互不相同的全部时长——不能只留最长时长，
    因为短时长可能让灯只扫过遮挡行（对可见行位集为空），
    这正是"画面先看见甲、乙却真实在先"一类见证所必需的。
    """
    span = horizon_hi - horizon_lo
    d_hi = spec.duration_hi_ticks
    if d_hi is None:
        # 视界只约束未知起点；灯可以在视界外熄灭。
        # 与暗行相容的时长天然有界（首次撞上暗行即止），这里给出充分上界。
        d_hi = span + 1

    t_lo = spec.start_lo_ticks
    if t_lo is None:
        t_lo = horizon_lo
    t_hi = spec.start_hi_ticks
    if t_hi is None:
        t_hi = horizon_hi - spec.duration_lo_ticks
    # 显式问题视界与灯自身范围的交集（默认视界由曝光窗口推出，天然包含候选）
    t_lo = max(t_lo, horizon_lo)
    t_hi = min(t_hi, horizon_hi)

    out: dict[int, list[tuple[int, int]]] = {}
    for t in range(t_lo, t_hi + 1):
        options: list[tuple[int, int]] = []
        seen_masks: set[int] = set()
        for d in range(spec.duration_lo_ticks, d_hi + 1):
            end = t + d
            mask = 0
            ok = True
            for idx, r in enumerate(rows):
                if t < r.exp_hi and r.exp_lo < end:  # 半开区间严格相交
                    if r.state is RowState.DARK:
                        ok = False
                        break
                    mask |= 1 << idx
            if ok and mask not in seen_masks:
                seen_masks.add(mask)
                options.append((d, mask))
        if options:
            out[t] = options
    return out


def _build_trajectory(
    problem: Problem,
    cfg: _ReadoutConfig,
    ta: int,
    da: int,
    tb: int,
    db: int,
    relation: Relation,
) -> Trajectory:
    n_rows = len(problem.segments[0].frames[0].row_states)
    a_hi = ta + da
    b_hi = tb + db
    frames: list[FrameTrace] = []
    for si, (seg, starts) in enumerate(zip(problem.segments, cfg.frame_starts)):
        mode = cfg.modes[si]
        for fi, (frame, fs) in enumerate(zip(seg.frames, starts)):
            traces: list[RowTrace] = []
            for row, state in enumerate(frame.row_states):
                elo = fs + row_offset_ticks(mode, row, n_rows)
                ehi = elo + problem.exposure_ticks
                hit_a = ta < ehi and elo < a_hi
                hit_b = tb < ehi and elo < b_hi
                traces.append(RowTrace(row, elo, ehi, state, hit_a, hit_b))
            frames.append(
                FrameTrace(si, fi, fs, frame.dropped_before, tuple(traces))
            )
    return Trajectory(
        modes=cfg.modes,
        frame_starts=cfg.frame_starts,
        light_a_start=ta,
        light_a_duration=da,
        light_b_start=tb,
        light_b_duration=db,
        exposure_ticks=problem.exposure_ticks,
        frames=tuple(frames),
        relation=relation,
    )


def _classify(ta: int, tb: int) -> Relation:
    if ta < tb:
        return Relation.A_BEFORE_B
    if ta == tb:
        return Relation.SIMULTANEOUS
    return Relation.A_AFTER_B


def _solve_lights(
    problem: Problem, cfg: _ReadoutConfig
) -> list[tuple[Relation, Trajectory]]:
    all_rows = _all_exposure_rows(problem, cfg)
    horizon_lo, horizon_hi = _effective_horizon(problem, all_rows)
    rows = [r for r in all_rows if r.state is not RowState.OCCLUDED]
    lit_mask = 0
    for idx, r in enumerate(rows):
        if r.state is RowState.LIT:
            lit_mask |= 1 << idx

    cand_a = _light_candidates(
        problem.light_a, horizon_lo, horizon_hi, rows
    )
    cand_b = _light_candidates(
        problem.light_b, horizon_lo, horizon_hi, rows
    )
    if not cand_a or not cand_b:
        return []

    found: dict[Relation, Trajectory] = {}
    for ta, options_a in cand_a.items():
        for tb, options_b in cand_b.items():
            for da, ma in options_a:
                for db, mb in options_b:
                    # 只要求亮行被两灯联合覆盖；候选已各自保证不碰任何暗行
                    if (ma | mb) & lit_mask != lit_mask:
                        continue
                    relation = _classify(ta, tb)
                    if relation in found:
                        continue
                    found[relation] = _build_trajectory(
                        problem, cfg, ta, da, tb, db, relation
                    )
                    if len(found) == 3:
                        return list(found.items())
    return list(found.items())


# --------------------------------------------------------------------------- #
# 第三阶段：不可行时的矛盾最小化
# --------------------------------------------------------------------------- #

def _subproblem_with_observations(
    problem: Problem, keep: set[tuple[int, int, int]]
) -> Problem:
    new_segments: list[SegmentSpec] = []
    for si, seg in enumerate(problem.segments):
        new_frames: list[FrameSpec] = []
        for fi, frame in enumerate(seg.frames):
            states = tuple(
                st if (si, fi, row) in keep else RowState.OCCLUDED
                for row, st in enumerate(frame.row_states)
            )
            new_frames.append(
                FrameSpec(
                    frame.start_lo_ticks,
                    frame.start_hi_ticks,
                    states,
                    frame.dropped_before,
                )
            )
        new_segments.append(
            SegmentSpec(
                tuple(new_frames), seg.mode_candidates, seg.frame_period_ticks
            )
        )
    return Problem(
        tuple(new_segments),
        problem.exposure_ticks,
        problem.light_a,
        problem.light_b,
        problem.mode_switch_allowed_after,
        problem.horizon_lo_ticks,
        problem.horizon_hi_ticks,
        problem.tick,
    )


def _all_observation_keys(
    problem: Problem,
) -> list[tuple[int, int, int, RowState]]:
    keys = []
    for si, seg in enumerate(problem.segments):
        for fi, frame in enumerate(seg.frames):
            for row, st in enumerate(frame.row_states):
                if st is not RowState.OCCLUDED:
                    keys.append((si, fi, row, st))
    return keys


def _feasible(
    problem: Problem, configs: list[_ReadoutConfig] | None = None
) -> bool:
    if configs is None:
        configs = _enumerate_readouts(problem)
    if not configs:
        return False
    for cfg in configs:
        if _solve_lights(problem, cfg):
            return True
    return False


def _minimal_contradiction(
    problem: Problem, configs: list[_ReadoutConfig]
) -> Contradiction:
    observations = _all_observation_keys(problem)
    keep = {(si, fi, row) for si, fi, row, _ in observations}

    # 贪心删除：删掉后仍不可行，则该观察不参与最小矛盾核
    for si, fi, row, _ in observations:
        trial = keep - {(si, fi, row)}
        if not _feasible(
            _subproblem_with_observations(problem, trial), configs
        ):
            keep = trial

    core = [
        (si, fi, row, st)
        for si, fi, row, st in observations
        if (si, fi, row) in keep
    ]
    if not core:
        return Contradiction(
            reasons=("在给定视界与灯时长范围内不存在任何可行灯区间",),
            conflicting_observations=(),
            stage="light_domains",
        )
    n_lit = sum(1 for *_, st in core if st is RowState.LIT)
    n_dark = len(core) - n_lit
    reasons = (
        f"亮行要求({n_lit}行)与暗行要求({n_dark}行)在全部读出配置、"
        "整数灯起点与时长候选下均无法同时满足（半开区间相交判定）",
    )
    return Contradiction(
        reasons=reasons,
        conflicting_observations=tuple(core),
        stage="observations",
    )


# --------------------------------------------------------------------------- #
# 公开入口
# --------------------------------------------------------------------------- #

def solve(problem: Problem) -> SolveResult:
    """核对一个完整问题，返回全部可行先后关系与见证轨迹（或矛盾诊断）。"""
    configs = _enumerate_readouts(problem)
    if not configs:
        return SolveResult(
            feasible=False,
            relations=frozenset(),
            witnesses={},
            contradiction=Contradiction(
                reasons=(
                    "不存在满足各帧起点范围与掉帧整周期跨距、"
                    "并遵守片间模式切换规则的读出配置",
                ),
                conflicting_observations=(),
                stage="readout",
            ),
            n_readout_configs=0,
        )

    found: dict[Relation, Trajectory] = {}
    for cfg in configs:
        for relation, trajectory in _solve_lights(problem, cfg):
            found.setdefault(relation, trajectory)
        if len(found) == 3:
            break

    if found:
        return SolveResult(
            feasible=True,
            relations=frozenset(found),
            witnesses=found,
            contradiction=None,
            n_readout_configs=len(configs),
        )

    return SolveResult(
        feasible=False,
        relations=frozenset(),
        witnesses={},
        contradiction=_minimal_contradiction(problem, configs),
        n_readout_configs=len(configs),
    )
