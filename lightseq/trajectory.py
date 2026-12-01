"""求解结果：可行先后关系、可重绘的曝光轨迹与矛盾诊断。"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    Direction,
    FrameSpec,
    LightSpec,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    row_offset_ticks,
)


@dataclass(frozen=True)
class RowTrace:
    """一行的完整曝光信息（半开区间 ``[start_ticks, end_ticks)``）。"""

    row: int
    start_ticks: int
    end_ticks: int
    observed: RowState
    lit_by_a: bool
    lit_by_b: bool


@dataclass(frozen=True)
class FrameTrace:
    """一帧的起点、掉帧位置与逐行曝光轨迹。"""

    segment_index: int
    frame_index: int
    start_ticks: int
    dropped_before: int
    rows: tuple[RowTrace, ...]


@dataclass(frozen=True)
class Trajectory:
    """一条可重绘的完整解释：读出配置 + 两灯区间 + 全部行曝光区间。"""

    modes: tuple[ReadoutMode, ...]
    frame_starts: tuple[tuple[int, ...], ...]  # 每个片段一组帧起点
    light_a_start: int
    light_a_duration: int
    light_b_start: int
    light_b_duration: int
    exposure_ticks: int
    frames: tuple[FrameTrace, ...]
    relation: Relation

    def light_interval(self, which: str) -> tuple[int, int]:
        """返回某灯的半开亮灯区间 ``(start, end)``。"""
        if which == "a":
            return self.light_a_start, self.light_a_start + self.light_a_duration
        if which == "b":
            return self.light_b_start, self.light_b_start + self.light_b_duration
        raise ValueError("which 只能是 'a' 或 'b'")

    def render_text(self) -> str:
        """渲染为纯文本时序图，便于人工重绘/复核。"""
        lo = min(
            min(r.start_ticks for fr in self.frames for r in fr.rows),
            self.light_a_start,
            self.light_b_start,
        )
        hi = max(
            max(r.end_ticks for fr in self.frames for r in fr.rows),
            self.light_a_start + self.light_a_duration,
            self.light_b_start + self.light_b_duration,
        )
        width = max(1, hi - lo)
        lines = [
            f"relation={self.relation.value}  E={self.exposure_ticks}  "
            f"window=[{lo},{hi})",
            f"灯甲 A: [{self.light_a_start},"
            f"{self.light_a_start + self.light_a_duration})",
            f"灯乙 B: [{self.light_b_start},"
            f"{self.light_b_start + self.light_b_duration})",
            "-" * (width + 20),
        ]

        def bar(start: int, end: int, ch: str) -> str:
            a = max(0, start - lo)
            b = max(0, end - lo)
            return " " * a + ch * (b - a) + " " * (width - b)

        lines.append("A  |" + bar(self.light_a_start,
                                  self.light_a_start + self.light_a_duration, "#"))
        lines.append("B  |" + bar(self.light_b_start,
                                  self.light_b_start + self.light_b_duration, "#"))
        for fr in self.frames:
            mode = self.modes[fr.segment_index]
            lines.append(
                f"-- 片段{fr.segment_index} 帧{fr.frame_index} "
                f"start={fr.start_ticks} drop={fr.dropped_before} "
                f"mode={mode.direction.value}/step{mode.step_ticks}"
            )
            for r in fr.rows:
                mark = {
                    RowState.LIT: "L",
                    RowState.DARK: "D",
                    RowState.OCCLUDED: "X",
                }[r.observed]
                who = ("A" if r.lit_by_a else "-") + ("B" if r.lit_by_b else "-")
                lines.append(
                    f"r{r.row:<2}{mark}{who}|" + bar(r.start_ticks, r.end_ticks, "=")
                )
        return "\n".join(lines)


@dataclass(frozen=True)
class Contradiction:
    """不可行时的矛盾诊断：一个最小的相互冲突观察/约束子集。"""

    reasons: tuple[str, ...]
    conflicting_observations: tuple[tuple[int, int, RowState], ...]
    stage: str

    def describe(self) -> str:
        locs = ", ".join(
            f"片段{s}帧{f}行{r}={st.value}"
            for s, f, r, st in self.conflicting_observations
        )
        head = f"[阶段={self.stage}] " + "；".join(self.reasons)
        if locs:
            head += f"；冲突观察: {locs}"
        return head


@dataclass(frozen=True)
class SolveResult:
    """``solve`` 的返回值。"""

    feasible: bool
    relations: frozenset[Relation]
    witnesses: dict[Relation, Trajectory]
    contradiction: Contradiction | None
    n_readout_configs: int

    def describe(self) -> str:
        if self.feasible:
            names = {
                Relation.A_BEFORE_B: "甲严格先于乙",
                Relation.SIMULTANEOUS: "同时",
                Relation.A_AFTER_B: "甲严格晚于乙",
            }
            keep = [names[r] for r in Relation if r in self.relations]
            return (
                f"可行；成立的先后关系: {', '.join(keep)}；"
                f"枚举读出配置 {self.n_readout_configs} 组"
            )
        assert self.contradiction is not None
        return "不可行：" + self.contradiction.describe()


def _intersects(a_lo: int, a_hi: int, b_lo: int, b_hi: int) -> bool:
    """两个半开区间是否严格相交。"""
    return a_lo < b_hi and b_lo < a_hi


def verify_trajectory(
    problem, trajectory: Trajectory
) -> list[str]:
    """独立复核一条轨迹是否满足题面全部约束；返回错误信息列表（空列表即通过）。

    该函数不依赖求解器内部数据结构，只按题面规则逐条重算，供测试与审计使用。
    """
    errors: list[str] = []
    segments: tuple[SegmentSpec, ...] = problem.segments
    exposure = problem.exposure_ticks

    # 1. 片段数、模式候选、片间最多一次切换且只能在标记空档
    if len(trajectory.modes) != len(segments):
        errors.append("轨迹片段数与问题不一致")
        return errors
    for si, (seg, mode) in enumerate(zip(segments, trajectory.modes)):
        if mode not in seg.mode_candidates:
            errors.append(f"片段{si} 使用了不在候选集合内的读出模式")
    switches = [
        i for i in range(len(segments) - 1)
        if trajectory.modes[i] != trajectory.modes[i + 1]
    ]
    if len(switches) > 1:
        errors.append("读出模式切换超过一次")
    for i in switches:
        if i not in problem.mode_switch_allowed_after:
            errors.append(f"片段{i}与片段{i+1}之间的空档未标记，不允许切换模式")

    # 2. 帧起点范围、掉帧只跨过整帧周期
    for si, seg in enumerate(segments):
        starts = trajectory.frame_starts[si]
        if len(starts) != len(seg.frames):
            errors.append(f"片段{si} 帧起点数量不符")
            continue
        prev: int | None = None
        for fi, (frame, start) in enumerate(zip(seg.frames, starts)):
            if not frame.start_lo_ticks <= start <= frame.start_hi_ticks:
                errors.append(f"片段{si}帧{fi} 起点 {start} 超出给定范围")
            if prev is not None:
                gap = start - prev
                expect = (frame.dropped_before + 1) * seg.frame_period_ticks
                if gap != expect:
                    errors.append(
                        f"片段{si}帧{fi} 跨距 {gap} 不等于掉帧要求的 {expect}"
                    )
            prev = start

    # 3. 灯区间整数刻度、范围与时长
    for name, spec, t, d in (
        ("A", problem.light_a, trajectory.light_a_start,
         trajectory.light_a_duration),
        ("B", problem.light_b, trajectory.light_b_start,
         trajectory.light_b_duration),
    ):
        _check_light(errors, name, spec, t, d, problem)

    # 4. 逐行半开区间相交复核亮/暗/遮挡
    flat = [
        (si, fi, frame)
        for si, seg in enumerate(segments)
        for fi, frame in enumerate(seg.frames)
    ]
    if len(flat) != len(trajectory.frames):
        errors.append("轨迹帧数与问题不符")
        return errors
    a_lo, a_hi = trajectory.light_interval("a")
    b_lo, b_hi = trajectory.light_interval("b")
    n_rows = len(segments[0].frames[0].row_states)
    for (si, fi, frame), ft in zip(flat, trajectory.frames):
        mode = trajectory.modes[si]
        start = trajectory.frame_starts[si][fi]
        if ft.start_ticks != start:
            errors.append(f"片段{si}帧{fi} 轨迹起点不一致")
        if len(ft.rows) != n_rows:
            errors.append(f"片段{si}帧{fi} 行数不符")
            continue
        for row, rt in enumerate(ft.rows):
            offset = row_offset_ticks(mode, row, n_rows)
            exp_lo = start + offset
            exp_hi = exp_lo + exposure
            if (rt.start_ticks, rt.end_ticks) != (exp_lo, exp_hi):
                errors.append(
                    f"片段{si}帧{fi}行{row} 曝光区间应为[{exp_lo},{exp_hi})"
                )
            hit_a = _intersects(exp_lo, exp_hi, a_lo, a_hi)
            hit_b = _intersects(exp_lo, exp_hi, b_lo, b_hi)
            if (rt.lit_by_a, rt.lit_by_b) != (hit_a, hit_b):
                errors.append(f"片段{si}帧{fi}行{row} 灯相交标记错误")
            observed = frame.row_states[row]
            if rt.observed is not observed:
                errors.append(f"片段{si}帧{fi}行{row} 观察状态记录错误")
            if observed is RowState.LIT and not (hit_a or hit_b):
                errors.append(f"片段{si}帧{fi}行{row} 观察为亮但无灯相交")
            if observed is RowState.DARK and (hit_a or hit_b):
                errors.append(f"片段{si}帧{fi}行{row} 观察为暗但有灯相交")
            # OCCLUDED：不提供约束

    # 5. 关系标签与真实起点一致
    ta, tb = trajectory.light_a_start, trajectory.light_b_start
    expect = (
        Relation.A_BEFORE_B if ta < tb
        else Relation.SIMULTANEOUS if ta == tb
        else Relation.A_AFTER_B
    )
    if trajectory.relation is not expect:
        errors.append("轨迹关系标签与真实起点比较结果不符")
    return errors


def _check_light(
    errors: list[str],
    name: str,
    spec: LightSpec,
    start: int,
    duration: int,
    problem,
) -> None:
    if spec.start_lo_ticks is not None and start < spec.start_lo_ticks:
        errors.append(f"灯{name} 起点低于给定下界")
    if spec.start_hi_ticks is not None and start > spec.start_hi_ticks:
        errors.append(f"灯{name} 起点高于给定上界")
    if duration < spec.duration_lo_ticks:
        errors.append(f"灯{name} 时长低于给定下界")
    hi = spec.duration_hi_ticks
    if hi is not None and duration > hi:
        errors.append(f"灯{name} 时长高于给定上界")
    if problem.horizon_lo_ticks is not None and start < problem.horizon_lo_ticks:
        errors.append(f"灯{name} 起点越出全局视界下界")
    if problem.horizon_hi_ticks is not None and start > problem.horizon_hi_ticks:
        errors.append(f"灯{name} 起点越出全局视界上界（视界只约束起点）")
