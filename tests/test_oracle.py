"""随机化性质测试：用独立暴力预言机核对求解器的关系集合。

预言机不调用求解器任何内部函数，只按题面规则在小整数域上全枚举：
帧起点、模式、灯起点/时长的笛卡尔积，逐条检查半开区间相交约束，
然后与 ``solve`` 给出的可行关系集合比对。
"""

from __future__ import annotations

import itertools
import random
import unittest

from lightseq import (
    Direction,
    FrameSpec,
    LightSpec,
    Problem,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    solve,
    verify_trajectory,
)

L = RowState.LIT
D = RowState.DARK
X = RowState.OCCLUDED


def _offset(mode: ReadoutMode, row: int, n_rows: int) -> int:
    if mode.direction is Direction.TOP_DOWN:
        return row * mode.step_ticks
    return (n_rows - 1 - row) * mode.step_ticks


def _brute_force_relations(problem: Problem) -> set[Relation]:
    """独立暴力枚举全部整数候选，返回可行关系集合（不依赖求解器）。"""
    n_rows = len(problem.segments[0].frames[0].row_states)
    exposure = problem.exposure_ticks

    seg_options = []
    for seg in problem.segments:
        start_choices = []
        first = seg.frames[0]
        for s0 in range(first.start_lo_ticks, first.start_hi_ticks + 1):
            seq = [s0]
            prev = s0
            for frame in seg.frames[1:]:
                nxt = prev + (frame.dropped_before + 1) * seg.frame_period_ticks
                if not frame.start_lo_ticks <= nxt <= frame.start_hi_ticks:
                    seq = None
                    break
                seq.append(nxt)
                prev = nxt
            if seq is not None:
                start_choices.append(tuple(seq))
        seg_options.append((list(seg.mode_candidates), start_choices))

    hlo = problem.horizon_lo_ticks
    hhi = problem.horizon_hi_ticks
    all_windows = [
        (
            fs + _offset(mode, row, n_rows),
            fs + _offset(mode, row, n_rows) + exposure,
        )
        for seg, (modes, choices) in zip(problem.segments, seg_options)
        for mode in modes
        for starts in choices
        for fs in starts
        for row in range(n_rows)
    ]
    if hlo is None:
        hlo = min(w[0] for w in all_windows) - 1
    if hhi is None:
        hhi = max(w[1] for w in all_windows) + 1

    def light_domains(spec: LightSpec) -> list[tuple[int, int]]:
        lo = spec.start_lo_ticks if spec.start_lo_ticks is not None else hlo
        hi = spec.start_hi_ticks if spec.start_hi_ticks is not None else hhi - 1
        lo, hi = max(lo, hlo), min(hi, hhi)
        dhi = spec.duration_hi_ticks
        if dhi is None:
            dhi = hhi - hlo + 1
        return [
            (t, d)
            for t in range(lo, hi + 1)
            for d in range(spec.duration_lo_ticks, dhi + 1)
        ]

    dom_a = light_domains(problem.light_a)
    dom_b = light_domains(problem.light_b)

    feasible_relations: set[Relation] = set()
    mode_combos = list(
        itertools.product(*(opts[0] for opts in seg_options))
    )
    start_combos = list(
        itertools.product(*(opts[1] for opts in seg_options))
    )
    allowed = problem.mode_switch_allowed_after
    for modes in mode_combos:
        switches = [
            i for i in range(len(modes) - 1) if modes[i] != modes[i + 1]
        ]
        if len(switches) > 1 or any(i not in allowed for i in switches):
            continue
        for starts_combo in start_combos:
            windows = []  # (lo, hi, state)
            for si, seg in enumerate(problem.segments):
                mode = modes[si]
                for fi, frame in enumerate(seg.frames):
                    fs = starts_combo[si][fi]
                    for row, state in enumerate(frame.row_states):
                        elo = fs + _offset(mode, row, n_rows)
                        windows.append((elo, elo + exposure, state))
            for ta, da in dom_a:
                a_lo, a_hi = ta, ta + da
                a_ok = all(
                    state is not RowState.DARK
                    or not (a_lo < ehi and elo < a_hi)
                    for elo, ehi, state in windows
                )
                if not a_ok:
                    continue
                for tb, db in dom_b:
                    b_lo, b_hi = tb, tb + db
                    ok = True
                    for elo, ehi, state in windows:
                        if state is RowState.OCCLUDED:
                            continue
                        hit_a = a_lo < ehi and elo < a_hi
                        hit_b = b_lo < ehi and elo < b_hi
                        if state is RowState.LIT and not (hit_a or hit_b):
                            ok = False
                            break
                        if state is RowState.DARK and (hit_a or hit_b):
                            ok = False
                            break
                    if not ok:
                        continue
                    if ta < tb:
                        feasible_relations.add(Relation.A_BEFORE_B)
                    elif ta == tb:
                        feasible_relations.add(Relation.SIMULTANEOUS)
                    else:
                        feasible_relations.add(Relation.A_AFTER_B)
    return feasible_relations


class OraclePropertyTest(unittest.TestCase):
    def test_solver_matches_brute_force_on_random_small_cases(self):
        rng = random.Random(20261202)
        modes = (
            ReadoutMode(Direction.TOP_DOWN, 1),
            ReadoutMode(Direction.TOP_DOWN, 2),
            ReadoutMode(Direction.BOTTOM_UP, 1),
        )
        states = (L, D, X)
        for case_id in range(60):
            n_rows = rng.randint(2, 4)
            n_frames = rng.randint(1, 2)
            frames = []
            for _ in range(n_frames):
                row_states = tuple(rng.choice(states) for _ in range(n_rows))
                if not any(s is L for s in row_states):
                    row_states = (L,) + row_states[1:]
                frames.append(
                    FrameSpec(
                        start_lo_ticks=0,
                        start_hi_ticks=rng.randint(0, 2),
                        row_states=row_states,
                    )
                )
            seg = SegmentSpec(
                tuple(frames),
                tuple(rng.sample(modes, k=rng.randint(1, 2))),
                frame_period_ticks=rng.randint(4, 8),
            )
            problem = Problem(
                segments=(seg,),
                exposure_ticks=rng.randint(1, 2),
                light_a=LightSpec(
                    duration_lo_ticks=1,
                    duration_hi_ticks=rng.randint(1, 3),
                ),
                light_b=LightSpec(
                    duration_lo_ticks=1,
                    duration_hi_ticks=rng.randint(1, 3),
                ),
                horizon_lo_ticks=0,
                horizon_hi_ticks=10,
            )
            result = solve(problem)
            expected = _brute_force_relations(problem)
            self.assertEqual(
                set(result.relations),
                expected,
                msg=f"随机用例 {case_id} 与暴力预言机不一致",
            )
            if result.feasible:
                for trajectory in result.witnesses.values():
                    self.assertEqual(
                        verify_trajectory(problem, trajectory), []
                    )
            else:
                self.assertIsNotNone(result.contradiction)

    def test_two_segment_switch_rule_matches_oracle(self):
        rng = random.Random(77)
        td1 = ReadoutMode(Direction.TOP_DOWN, 1)
        bu1 = ReadoutMode(Direction.BOTTOM_UP, 1)
        for case_id in range(25):
            f0 = FrameSpec(
                0, rng.randint(0, 2),
                tuple(rng.choice((L, D, X)) for _ in range(3)),
            )
            f1 = FrameSpec(
                0, rng.randint(0, 2),
                tuple(rng.choice((L, D, X)) for _ in range(3)),
            )
            seg0 = SegmentSpec((f0,), (td1, bu1), frame_period_ticks=6)
            seg1 = SegmentSpec((f1,), (td1, bu1), frame_period_ticks=6)
            allowed = frozenset({0}) if rng.random() < 0.5 else frozenset()
            problem = Problem(
                segments=(seg0, seg1),
                exposure_ticks=1,
                light_a=LightSpec(1, 2),
                light_b=LightSpec(1, 2),
                mode_switch_allowed_after=allowed,
                horizon_lo_ticks=0,
                horizon_hi_ticks=9,
            )
            result = solve(problem)
            self.assertEqual(
                set(result.relations),
                _brute_force_relations(problem),
                msg=f"双片段用例 {case_id} 不一致",
            )


if __name__ == "__main__":
    unittest.main()
