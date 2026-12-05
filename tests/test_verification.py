import _bootstrap  # noqa: F401  # 导入即修正 sys.path
import time
import unittest
from dataclasses import replace
from fractions import Fraction

from printer_match.matcher import match_evidence, match_session
from printer_match.verification import (
    all_records_pass,
    verify_match,
    verify_result,
)
from tests.synthetic import (
    linear_session,
    make_evidence,
    make_session,
)


class VerificationTest(unittest.TestCase):
    def setUp(self):
        self.session = make_session(
            "backfeed",
            {1: 100, 2: 400, 3: 250, 4: 260, 5: 600},
        )
        self.evidence = make_evidence(
            ["M0", "M1", "M2", "M3"],
            [(0, 1, 15.0), (1, 2, 15.0), (2, 3, 20.0)],
            0.08,
            0.12,
        )
        self.matches = match_session(self.session, self.evidence)

    def test_every_returned_solution_passes_independent_recompute(self):
        self.assertTrue(self.matches)
        for match in self.matches:
            records = verify_match(match, self.session, self.evidence)
            self.assertTrue(
                all_records_pass(records),
                msg=f"复核失败：{records}",
            )

    def test_verify_result_covers_all_sessions(self):
        other = linear_session("other", 100, 10)
        result = match_evidence(
            self.evidence, [other, self.session]
        )
        verified = verify_result(
            result, [other, self.session], self.evidence
        )
        # 每个候选解都有一条独立复核入口，且全部通过。
        self.assertEqual(len(verified), len(result.sessions))
        for records in verified.values():
            self.assertTrue(all_records_pass(records))

    def test_tampered_steps_get_flagged(self):
        match = self.matches[0]
        tampered_assignment = replace(
            match.assignments[0], steps=match.assignments[0].steps + 1
        )
        tampered = replace(
            match,
            assignments=(tampered_assignment,) + match.assignments[1:],
        )
        records = verify_match(tampered, self.session, self.evidence)
        self.assertFalse(all_records_pass(records))
        self.assertTrue(
            any(
                record["kind"] == "steps_consistency" and not record["ok"]
                for record in records
            )
        )

    def test_tampered_step_per_move_gets_flagged(self):
        match = self.matches[0]
        tampered = replace(
            match, step_per_move=match.step_per_move + Fraction(1, 100)
        )
        records = verify_match(tampered, self.session, self.evidence)
        self.assertFalse(all_records_pass(records))
        self.assertTrue(
            any(
                record["kind"] == "constraint_distance" and not record["ok"]
                for record in records
            )
        )

    def test_unknown_line_gets_flagged(self):
        match = self.matches[0]
        tampered_assignment = replace(match.assignments[0], line=999)
        tampered = replace(
            match,
            assignments=(tampered_assignment,) + match.assignments[1:],
        )
        records = verify_match(tampered, self.session, self.evidence)
        self.assertFalse(all_records_pass(records))


class SmokeScaleTest(unittest.TestCase):
    def test_larger_synthetic_package_finishes_and_recomputes(self):
        # 较大规模冒烟：每台机器 500 个打点事件、两台机器、5 个标记、
        # 4 条间距约束，验证枚举在区间交剪枝下仍可快速完成。
        # 取整步距 d=0.1 与每行走纸 100 步，使所有纸面距离都是整数，
        # 精确分数运算下区间交非空（非整数距离的精确语义另由
        # FloatPrecisionTest 覆盖）。
        session_a = linear_session("printer-A", 100, 500)
        session_b = linear_session("printer-B", 140, 500)

        # 真相取自 A：行 40/120/230/360/470，真实步距 0.1。
        def pos(line: int) -> int:
            return line * 100

        d = Fraction(1, 10)
        lines = [40, 120, 230, 360, 470]
        pairs = []
        for left, right in [(0, 1), (1, 2), (2, 3), (0, 4)]:
            distance = float(
                Fraction(pos(lines[right]) - pos(lines[left])) * d
            )
            pairs.append((left, right, distance))
        evidence = make_evidence(
            ["M0", "M1", "M2", "M3", "M4"], pairs, 0.09, 0.11
        )

        start = time.perf_counter()
        result = match_evidence(evidence, [session_a, session_b])
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 5.0)

        # 真相解必须出现在 A 的候选解中并通过独立复核。
        target = next(
            (
                match
                for match in result.sessions
                if match.session_id == "printer-A"
                and [a.line for a in match.assignments] == lines
            ),
            None,
        )
        self.assertIsNotNone(target, "合成真相解未被枚举出来")
        records = verify_match(target, session_a, evidence)
        self.assertTrue(all_records_pass(records), msg=records)
        self.assertEqual(target.step_per_move, d)


if __name__ == "__main__":
    unittest.main()
