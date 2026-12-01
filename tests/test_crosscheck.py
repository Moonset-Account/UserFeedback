"""交叉校验：朴素全枚举预言机 vs 生产求解器。

预言机用最直白的方式（itertools.product 穷举 + 逐条回放 + 独立偏移扫描）
重新实现一遍判定逻辑，与 :mod:`typewriter_forensics.solver` 互不为同一
实现，用于交叉验证三态结论与相容历史数量。
"""

import itertools
import unittest

from _helpers import (
    Backspace,
    Correct,
    CorrectionObservation,
    PaperObservation,
    RibbonObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import IMPOSSIBLE, NECESSARY, POSSIBLE, replay, solve
from typewriter_forensics.machine import visible_dots


def oracle_solve(problem):
    """返回 (相容动作历史集合, {询问: 三态})。"""
    choices = [tuple(c) for c in problem.step_candidates]
    compatible = set()
    ever_flags = {q: [] for q in problem.queries}

    ribbon_cells = (
        problem.ribbon_observation.cells
        if problem.ribbon_observation is not None
        else ()
    )
    corr_cells = (
        problem.correction_observation.cells
        if problem.correction_observation is not None
        else ()
    )

    def offsets_ok(tape, cells, offset_range, length):
        lo, hi = offset_range
        for offset in range(lo, hi + 1):
            if all(
                0 <= offset + k < length and tape.get(offset + k) == expected
                for k, expected in enumerate(cells)
            ):
                return True
        return False

    for actions in itertools.product(*choices):
        run = replay(problem, actions)
        if run.error is not None:
            continue
        state = run.final_state
        if ribbon_cells and not offsets_ok(
            state.ribbon,
            ribbon_cells,
            problem.ribbon_offset_range,
            state.strike_count,
        ):
            continue
        if corr_cells and not offsets_ok(
            state.correction_tape,
            corr_cells,
            problem.correction_offset_range,
            state.correction_count,
        ):
            continue
        paper_ok = all(
            obs.observed is None
            or visible_dots(state, problem, obs.column) == obs.observed
            for obs in problem.paper_observations
        )
        if not paper_ok:
            continue

        compatible.add(actions)
        for column, glyph in problem.queries:
            ever_flags[(column, glyph)].append(
                any(
                    layer.glyph == glyph
                    for layer in state.paper.get(column, ())
                )
            )

    verdicts = {}
    for query, flags in ever_flags.items():
        if not compatible:
            verdicts[query] = "no_history"
        elif all(flags):
            verdicts[query] = NECESSARY
        elif not any(flags):
            verdicts[query] = IMPOSSIBLE
        else:
            verdicts[query] = POSSIBLE
    return compatible, verdicts


class TestCrossCheckOracle(unittest.TestCase):
    def _assert_matches(self, problem):
        result = solve(problem)
        oracle_histories, oracle_verdicts = oracle_solve(problem)
        if not oracle_histories:
            self.assertEqual(result.status, "contradiction")
            self.assertEqual(result.compatible_histories, ())
            return
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            set(result.compatible_histories), oracle_histories
        )
        for column, glyph in problem.queries:
            self.assertEqual(
                result.verdict_of(column, glyph),
                oracle_verdicts[(column, glyph)],
            )

    def test_branching_with_corrections_and_tapes(self):
        problem = build_problem(
            [
                [Strike("A"), Strike("B")],
                [Backspace()],
                [Strike("B"), Strike("C")],
                [Backspace()],
                [Correct("B"), Correct("A")],
            ],
            move_range=(0, 3),
            ribbon_observation=RibbonObservation(("A", "B")),
            ribbon_offset_range=(0, 1),
            correction_observation=CorrectionObservation(("B",)),
            correction_offset_range=(0, 1),
            paper_observations=[PaperObservation(0, frozenset({(0, 0), (1, 0)}))],
            queries=[(0, "A"), (0, "B"), (0, "C")],
        )
        self._assert_matches(problem)

    def test_pure_branching_no_observations(self):
        problem = build_problem(
            [
                [Strike("A"), Strike("B")],
                [Strike("A"), Strike("C")],
                [Backspace(), Strike("B")],
            ],
            move_range=(0, 4),
            queries=[(0, "A"), (0, "B"), (1, "C")],
        )
        self._assert_matches(problem)

    def test_unsatisfiable_agrees(self):
        problem = build_problem(
            [[Strike("A"), Strike("B")]],
            ribbon_observation=RibbonObservation(("C",)),
            ribbon_offset_range=(0, 0),
            queries=[(0, "A")],
        )
        self._assert_matches(problem)

    def test_offset_windows_agree(self):
        problem = build_problem(
            [
                [Strike("A")],
                [Strike("A"), Strike("B")],
                [Backspace()],
                [Correct("A"), Correct("B")],
            ],
            move_range=(0, 3),
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(0, 1),
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(0, 1),
            queries=[(0, "A"), (0, "B"), (1, "A")],
        )
        self._assert_matches(problem)


if __name__ == "__main__":
    unittest.main()
