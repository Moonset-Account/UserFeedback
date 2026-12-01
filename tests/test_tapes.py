"""两带观察与全局起始偏移的测试。"""

import unittest

from _helpers import (
    Backspace,
    Correct,
    CorrectionObservation,
    RibbonObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import CONTRADICTION, solve
from typewriter_forensics.solver import (
    S_NO_CORRECTION_OFFSET,
    S_NO_RIBBON_OFFSET,
)


class TestRibbonOffsets(unittest.TestCase):
    def _problem(self, ribbon_obs, offset_range, correction_obs=None, corr_range=(0, 0)):
        actions = [Strike("A"), Strike("B"), Strike("A")]
        return build_problem(
            [[a] for a in actions],
            ribbon_observation=RibbonObservation(ribbon_obs) if ribbon_obs is not None else None,
            ribbon_offset_range=offset_range,
            correction_observation=correction_obs,
            correction_offset_range=corr_range,
        )

    def test_ribbon_offset_zero_matches(self):
        result = solve(self._problem(("A", "B", "A"), (0, 0)))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.witnesses[0].ribbon_offset, 0)

    def test_ribbon_global_offset_window(self):
        # 观察只看到带格 1..2，偏移 1 是唯一可行全局偏移
        result = solve(self._problem(("B", "A"), (0, 2)))
        self.assertEqual(result.status, "ok")
        offsets = {w.ribbon_offset for w in result.witnesses}
        self.assertEqual(offsets, {1})

    def test_ribbon_observation_mismatch_is_contradiction(self):
        result = solve(self._problem(("A", "A"), (0, 0)))
        self.assertEqual(result.status, CONTRADICTION)
        codes = [code for code, _ in result.failure_reasons]
        self.assertIn(S_NO_RIBBON_OFFSET, codes)

    def test_ribbon_offset_outside_used_length_rejected(self):
        # 偏移 2 会让第二个观察格落到不存在的带格 4
        result = solve(self._problem(("B", "A"), (2, 2)))
        self.assertEqual(result.status, CONTRADICTION)


class TestCorrectionTapeOffsets(unittest.TestCase):
    def test_effective_corrections_mapped_with_global_offset(self):
        # 带格使用：0 无效纠错；1 提起 A；观察只看到 A，偏移须为 1
        actions = [
            Strike("A"),
            Backspace(),
            Correct("B"),  # 无效，占用带格 0
            Correct("A"),  # 有效，写入带格 1
        ]
        problem = build_problem(
            [[a] for a in actions],
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(0, 0),
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(0, 2),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            {w.correction_offset for w in result.witnesses}, {1}
        )

    def test_correction_observation_mismatch_is_contradiction(self):
        actions = [Strike("A"), Backspace(), Correct("A")]
        problem = build_problem(
            [[a] for a in actions],
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(0, 0),
            correction_observation=CorrectionObservation(("B",)),
            correction_offset_range=(0, 0),
        )
        result = solve(problem)
        self.assertEqual(result.status, CONTRADICTION)
        codes = [code for code, _ in result.failure_reasons]
        self.assertIn(S_NO_CORRECTION_OFFSET, codes)

    def test_two_tapes_have_independent_offsets(self):
        # 色带偏移与纠错带偏移分别取不同值，互不绑定
        actions = [
            Strike("A"),
            Strike("B"),
            Backspace(),
            Backspace(),
            Correct("A"),
        ]
        # 色带格 0=A,1=B；纠错带格 0=A
        problem = build_problem(
            [[a] for a in actions],
            ribbon_observation=RibbonObservation(("B",)),  # 命中带格 1 -> 偏移 1
            ribbon_offset_range=(0, 1),
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(0, 0),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        w = result.witnesses[0]
        self.assertEqual(w.ribbon_offset, 1)
        self.assertEqual(w.correction_offset, 0)


if __name__ == "__main__":
    unittest.main()
