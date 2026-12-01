"""证据可复演性测试：每条 Witness 都能独立回放并复现结论。"""

import unittest

from _helpers import (
    DOTS_A,
    DOTS_B,
    Backspace,
    Correct,
    PaperObservation,
    RibbonObservation,
    CorrectionObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import (
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    ever_struck,
    replay,
    solve,
    visible_dots,
)


class TestWitnessReplay(unittest.TestCase):
    def _problem(self):
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        return build_problem(
            [[Strike("A")], [Backspace()], [Strike("B")], [Backspace()], [Correct("B")]],
            ribbon_observation=RibbonObservation(("A", "B")),
            ribbon_offset_range=(0, 0),
            correction_observation=CorrectionObservation(("B",)),
            correction_offset_range=(0, 0),
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(0, "A"), (0, "B"), (0, "C")],
        )

    def test_each_witness_replays_without_error(self):
        result = solve(self._problem())
        self.assertEqual(result.status, "ok")
        self.assertTrue(result.witnesses)
        for witness in result.witnesses:
            self.assertIsNone(witness.replay.error)
            # 用同一动作历史独立再回放一次，结果一致
            fresh = replay(self._problem(), witness.actions)
            self.assertIsNone(fresh.error)
            self.assertEqual(
                fresh.final_state.ribbon, witness.replay.final_state.ribbon
            )
            self.assertEqual(
                fresh.final_state.correction_tape,
                witness.replay.final_state.correction_tape,
            )

    def test_yes_witness_supports_necessary_claim(self):
        result = solve(self._problem())
        verdict = result.queries[1]  # (0, B) 曾经打过，虽被提起
        self.assertEqual(verdict.verdict, NECESSARY)
        w = verdict.yes_witness
        self.assertTrue(ever_struck(w.replay.final_state, 0, "B"))

    def test_no_witness_supports_impossible_claim(self):
        result = solve(self._problem())
        verdict = result.queries[2]  # (0, C) 从未打过
        self.assertEqual(verdict.verdict, IMPOSSIBLE)
        w = verdict.no_witness
        self.assertFalse(ever_struck(w.replay.final_state, 0, "C"))

    def test_possible_verdict_carries_both_kinds_of_witness(self):
        problem = build_problem(
            [[Strike("A"), Strike("B")]],
            queries=[(0, "A")],
        )
        result = solve(problem)
        verdict = result.queries[0]
        self.assertEqual(verdict.verdict, POSSIBLE)
        self.assertTrue(
            ever_struck(verdict.yes_witness.replay.final_state, 0, "A")
        )
        self.assertFalse(
            ever_struck(verdict.no_witness.replay.final_state, 0, "A")
        )

    def test_witness_final_visible_matches_paper_observation(self):
        result = solve(self._problem())
        problem = self._problem()
        for witness in result.witnesses:
            for column, dots in witness.final_visible.items():
                self.assertEqual(
                    dots, visible_dots(witness.replay.final_state, problem, column)
                )

    def test_witness_records_offsets_used(self):
        result = solve(self._problem())
        w = result.witnesses[0]
        self.assertEqual(w.ribbon_offset, 0)
        self.assertEqual(w.correction_offset, 0)

    def test_trace_documents_lift_and_ribbon_preservation(self):
        problem = self._problem()
        result = solve(problem)
        run = result.witnesses[0].replay
        last = run.traces[-1]
        self.assertTrue(last.effective_correction)
        self.assertEqual(last.lifted_glyph, "B")
        self.assertEqual(last.correction_index, 0)
        # 纠错后色带仍是两次击打
        self.assertEqual(
            run.final_state.ribbon, {0: "A", 1: "B"}
        )


if __name__ == "__main__":
    unittest.main()
