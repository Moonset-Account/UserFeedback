"""输入本身矛盾的单列测试（结构校验，不进入搜索）。"""

import unittest

from _helpers import (
    Backspace,
    Correct,
    CorrectionObservation,
    Glyph,
    PaperObservation,
    RibbonObservation,
    Strike,
    build_problem,
    make_glyphs,
)
from typewriter_forensics import CONTRADICTION, Problem, solve
from typewriter_forensics.solver import (
    C_EMPTY_CANDIDATES,
    C_INVALID_CORRECTION_OFFSET,
    C_INVALID_MOVE_RANGE,
    C_INVALID_RIBBON_OFFSET,
    C_PAPER_COLUMN_OUT_OF_RANGE,
    C_QUERY_COLUMN_OUT_OF_RANGE,
    C_START_OUT_OF_RANGE,
    C_UNKNOWN_GLYPH_ACTION,
    C_UNKNOWN_GLYPH_CORRECTION,
    C_UNKNOWN_GLYPH_QUERY,
    C_UNKNOWN_GLYPH_RIBBON,
)


class TestStructuralContradictions(unittest.TestCase):
    def _codes(self, result):
        return {c.code for c in result.contradictions}

    def test_empty_step_candidates(self):
        problem = build_problem([[Strike("A")], []])
        result = solve(problem)
        self.assertEqual(result.status, CONTRADICTION)
        self.assertIn(C_EMPTY_CANDIDATES, self._codes(result))

    def test_invalid_move_range(self):
        problem = build_problem([[Strike("A")]], move_range=(2, 1))
        result = solve(problem)
        self.assertIn(C_INVALID_MOVE_RANGE, self._codes(result))

    def test_start_column_out_of_range(self):
        problem = build_problem(
            [[Strike("A")]], move_range=(0, 1), start_column=5
        )
        result = solve(problem)
        self.assertIn(C_START_OUT_OF_RANGE, self._codes(result))

    def test_unknown_glyph_in_action(self):
        problem = Problem.create(
            glyphs=make_glyphs(),
            step_candidates=[[Strike("Z")]],
            move_range=(0, 2),
        )
        result = solve(problem)
        self.assertIn(C_UNKNOWN_GLYPH_ACTION, self._codes(result))

    def test_unknown_glyph_in_query(self):
        problem = build_problem(
            [[Strike("A")]], queries=[(0, "Z")]
        )
        result = solve(problem)
        self.assertIn(C_UNKNOWN_GLYPH_QUERY, self._codes(result))

    def test_query_column_out_of_range(self):
        problem = build_problem(
            [[Strike("A")]], queries=[(9, "A")], move_range=(0, 2)
        )
        result = solve(problem)
        self.assertIn(C_QUERY_COLUMN_OUT_OF_RANGE, self._codes(result))

    def test_paper_column_out_of_range(self):
        problem = build_problem(
            [[Strike("A")]],
            paper_observations=[PaperObservation(9, frozenset())],
            move_range=(0, 2),
        )
        result = solve(problem)
        self.assertIn(C_PAPER_COLUMN_OUT_OF_RANGE, self._codes(result))

    def test_invalid_ribbon_offset_range(self):
        problem = build_problem(
            [[Strike("A")]],
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(3, 1),
        )
        result = solve(problem)
        self.assertIn(C_INVALID_RIBBON_OFFSET, self._codes(result))

    def test_invalid_correction_offset_range(self):
        problem = build_problem(
            [[Correct("A")]],
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(3, 1),
        )
        result = solve(problem)
        self.assertIn(C_INVALID_CORRECTION_OFFSET, self._codes(result))

    def test_unknown_glyph_in_ribbon_observation(self):
        problem = build_problem(
            [[Strike("A")]],
            ribbon_observation=RibbonObservation(("Z",)),
            ribbon_offset_range=(0, 0),
        )
        result = solve(problem)
        self.assertIn(C_UNKNOWN_GLYPH_RIBBON, self._codes(result))

    def test_unknown_glyph_in_correction_observation(self):
        problem = build_problem(
            [[Correct("A")]],
            correction_observation=CorrectionObservation(("Z",)),
            correction_offset_range=(0, 0),
        )
        result = solve(problem)
        self.assertIn(C_UNKNOWN_GLYPH_CORRECTION, self._codes(result))

    def test_duplicate_glyph_names_rejected(self):
        problem = Problem.create(
            glyphs=[Glyph.of("A", frozenset({(0, 0)})), Glyph.of("A", frozenset({(1, 1)}))],
            step_candidates=[[Strike("A")]],
            move_range=(0, 1),
        )
        result = solve(problem)
        self.assertEqual(result.status, CONTRADICTION)
        self.assertTrue(any(c.code == "duplicate_glyph_name" for c in result.contradictions))

    def test_structural_contradiction_short_circuits_search(self):
        # 同时存在结构矛盾时，不返回任何相容历史
        problem = build_problem([[]], queries=[(0, "Z")])
        result = solve(problem)
        self.assertEqual(result.status, CONTRADICTION)
        self.assertEqual(result.compatible_histories, ())
        self.assertEqual(len(self._codes(result)) >= 2, True)

    def test_observational_contradiction_distinct_from_structural(self):
        # 结构合法，但色带观察无法满足 -> 搜索层矛盾，带失败原因
        problem = build_problem(
            [[Strike("A")]],
            ribbon_observation=RibbonObservation(("B",)),
            ribbon_offset_range=(0, 0),
        )
        result = solve(problem)
        self.assertEqual(result.status, CONTRADICTION)
        self.assertEqual(
            result.contradictions[0].code, "observations_unsatisfiable"
        )
        self.assertTrue(result.failure_reasons)


if __name__ == "__main__":
    unittest.main()
