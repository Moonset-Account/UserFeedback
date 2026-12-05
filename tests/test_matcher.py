import _bootstrap  # noqa: F401  # 导入即修正 sys.path
import unittest
from fractions import Fraction

from printer_match.matcher import match_evidence, match_session
from tests.synthetic import linear_session, make_evidence, make_session


class NormalMatchTest(unittest.TestCase):
    def setUp(self):
        # 两台机器：A 每行走纸 100 步，B 每行走纸 150 步。
        # A 只保留到行 11：这样真相标记（末位在行 11）一旦整体下移一行
        # 就会越界，相对距离的平移不变性由会话边界自然锚定。
        self.session_a = linear_session("printer-A", 100, 11)
        self.session_b = linear_session("printer-B", 150, 11)
        # 合成真相：A 上的行 1/2/5/9/11，真实步距 0.1。
        # 距离：2-1 -> 100 步 -> 10.0；5-2 -> 300 步 -> 30.0；
        # 9-5 -> 400 步 -> 40.0；11-1 -> 1000 步 -> 100.0；
        # 9-1 -> 800 步 -> 80.0。
        self.evidence = make_evidence(
            ["M0", "M1", "M2", "M3", "M4"],
            [
                (0, 1, 10.0),
                (1, 2, 30.0),
                (2, 3, 40.0),
                (0, 4, 100.0),
                (0, 3, 80.0),
            ],
            step_min=0.099,
            step_max=0.101,
        )

    def test_only_matching_session_is_retained(self):
        result = match_evidence(
            self.evidence, [self.session_a, self.session_b]
        )
        matched_ids = {match.session_id for match in result.sessions}
        self.assertEqual(matched_ids, {"printer-A"})

    def test_assignment_and_step_are_recomputable(self):
        matches = match_session(self.session_a, self.evidence)
        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertEqual(
            [(a.marker_id, a.line, a.steps) for a in match.assignments],
            [
                ("M0", 1, 100),
                ("M1", 2, 200),
                ("M2", 5, 500),
                ("M3", 9, 900),
                ("M4", 11, 1100),
            ],
        )
        # 两条约束都反推出同一个步距 1/10，精确分数。
        self.assertEqual(match.step_per_move, Fraction(1, 10))
        self.assertEqual(match.feasible_step_min, Fraction(1, 10))
        self.assertEqual(match.feasible_step_max, Fraction(1, 10))
        for check in match.checks:
            self.assertEqual(check.residual, Fraction(0))
            self.assertEqual(
                check.paper_distance,
                check.implied_step * check.step_delta,
            )

    def test_result_is_sorted_and_deterministic(self):
        first = match_evidence(
            self.evidence, [self.session_b, self.session_a]
        ).to_dict()
        second = match_evidence(
            self.evidence, [self.session_a, self.session_b]
        ).to_dict()
        self.assertEqual(first, second)
        self.assertEqual(
            first["matched_sessions"][0]["session_id"], "printer-A"
        )

    def test_truncated_head_and_tail_are_allowed(self):
        # 会话首尾被裁掉，只剩真相行 5/9 以及两个不构成可行步距的残行。
        trimmed = make_session(
            "trimmed",
            {4: 400, 5: 500, 9: 900, 10: 1000},
        )
        # 收紧区间，使 400 步差（d=0.1）成为唯一可行间距：
        # 100/500/600 步差反推的 0.4/0.08/约0.067 都落在区间外。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 40.0)], 0.099, 0.101
        )
        matches = match_session(trimmed, evidence)
        self.assertEqual(len(matches), 1)
        self.assertEqual(
            [(a.marker_id, a.line) for a in matches[0].assignments],
            [("M0", 5), ("M1", 9)],
        )


class StepRangeBoundaryTest(unittest.TestCase):
    def setUp(self):
        # 会话里只有一对可承载两个标记的事件，步数差 300，
        # 约束距离 30 反推步距恰好 0.1 = 30 / 300。
        self.session = make_session(
            "S", {1: 100, 2: 400}
        )

    def test_step_on_both_bounds_is_accepted(self):
        # Fraction(0.1) 是 1/10 的浮点近似且略小，区间端点留出余量，
        # 精确真值 1/10 落在内部即可被接受。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 30.0)], 0.099, 0.101
        )
        matches = match_session(self.session, evidence)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].step_per_move, Fraction(1, 10))
        self.assertEqual(matches[0].feasible_step_min, Fraction(1, 10))
        self.assertEqual(matches[0].feasible_step_max, Fraction(1, 10))

    def test_step_just_outside_range_is_rejected(self):
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 30.0)], 0.1001, 0.2
        )
        self.assertEqual(match_session(self.session, evidence), ())
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 30.0)], 0.05, 0.0999
        )
        self.assertEqual(match_session(self.session, evidence), ())

    def test_contradictory_distances_leave_no_session(self):
        # 同一对标记的步距无法同时满足两条矛盾约束。
        evidence = make_evidence(
            ["M0", "M1", "M2"],
            [(0, 1, 30.0), (0, 2, 99.0)],  # 真相应为 70
            0.05,
            0.2,
        )
        session = linear_session("S", 100, 12)
        self.assertEqual(match_session(session, evidence), ())


class AllSolutionsRetainedTest(unittest.TestCase):
    def test_multiple_explanations_are_all_returned(self):
        # 单约束 + 宽松步距区间：凡步数差能让比值落在区间内的事件对都成立。
        session = make_session(
            "S",
            {
                1: 100,
                2: 300,  # 与行1差 200
                3: 500,  # 与行1差 400；与行2差 200
                4: 700,  # 与行2差 400；与行3差 200
            },
        )
        # 距离 20 要求 d = 20/步数差 落在区间 [0.049, 0.101] 内：
        # 步数差 200 -> d=0.1（接受），步数差 400 -> d=0.05（接受），
        # 步数差 600 -> d≈0.033（拒绝）。端点留出余量以避开 0.05/0.1
        # 的二进制浮点近似。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 20.0)], 0.049, 0.101
        )
        matches = match_session(session, evidence)
        line_pairs = {
            tuple(a.line for a in match.assignments) for match in matches
        }
        self.assertEqual(
            line_pairs,
            {(1, 2), (2, 3), (3, 4), (1, 3), (2, 4)},
        )
        # 被拒绝的恰是步数差 600 的两端事件对。
        self.assertNotIn((1, 4), line_pairs)
        # 每个解给出的步距都必须确实落在可行区间内且可复算。
        for match in matches:
            self.assertTrue(
                Fraction(1, 20)
                <= match.step_per_move
                <= Fraction(1, 10)
            )
            for check in match.checks:
                self.assertEqual(check.residual, Fraction(0))


class BackfeedTest(unittest.TestCase):
    def setUp(self):
        # 一次进纸后回退：行号递增，但行3、行4 的累计步数回落到先前位置。
        # 行:   1    2    3    4    5
        # 步数: 100  400  250  260  600
        self.session = make_session(
            "backfeed-printer",
            {1: 100, 2: 400, 3: 250, 4: 260, 5: 600},
        )
        self.assertTrue(self.session.has_backfeed())

    def test_backfeed_session_explains_markers_with_non_monotonic_lines(self):
        # 标记自上而下按物理位置：步数 100 -> 250 -> 400 -> 600，
        # 对应行号 1 -> 3 -> 2 -> 5（行3在行2之后打印，却压在更靠上的
        # 纸面位置）。真实步距 0.1：
        # 150 步 -> 15；150 步 -> 15；200 步 -> 20。
        evidence = make_evidence(
            ["M0", "M1", "M2", "M3"],
            [(0, 1, 15.0), (1, 2, 15.0), (2, 3, 20.0)],
            0.08,
            0.12,
        )
        matches = match_session(self.session, evidence)
        # 唯一能放下四个不同物理位置的对应。
        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertEqual(
            [(a.marker_id, a.line, a.steps) for a in match.assignments],
            [
                ("M0", 1, 100),
                ("M1", 3, 250),
                ("M2", 2, 400),
                ("M3", 5, 600),
            ],
        )
        self.assertTrue(match.uses_backfeed)
        self.assertEqual(match.step_per_move, Fraction(1, 10))

    def test_same_physical_position_cannot_hold_two_markers(self):
        # 行3(250) 与新增行6(250) 步数相同（叠印同一点），
        # 两个标记不能同时压在该位置。
        session = make_session(
            "overprint",
            {1: 100, 2: 400, 3: 250, 4: 260, 5: 600, 6: 250},
        )
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 15.0)], 0.08, 0.12
        )
        matches = match_session(session, evidence)
        for match in matches:
            steps = [a.steps for a in match.assignments]
            self.assertEqual(steps, sorted(steps))
            self.assertEqual(len(set(steps)), len(steps))
        # (100 -> 250) 只应出现一次，即便有两个事件都停在 250 步。
        signatures = {
            tuple(a.line for a in match.assignments) for match in matches
        }
        self.assertIn((1, 3), signatures)
        self.assertIn((1, 6), signatures)
        self.assertNotIn((3, 6), signatures)


class OptionalMarkerTest(unittest.TestCase):
    def test_optional_marker_can_be_skipped_and_its_constraints_drop(self):
        session = linear_session("S", 100, 12)
        # M1 缺失：约束 (M0,M2)=70（行2->行9，700步*0.1）仍可定位；
        # 约束 (M0,M1) 因 M1 跳过而失效。
        evidence = make_evidence(
            ["M0", "M1", "M2"],
            [(0, 1, 30.0), (0, 2, 70.0)],
            0.08,
            0.12,
            required=[True, False, True],
        )
        matches = match_session(session, evidence)
        # 跳过解（只放 M0/M2）与放置解（M0/M1/M2 全放）都应保留。
        signatures = {
            tuple((a.marker_id, a.line) for a in match.assignments)
            for match in matches
        }
        self.assertIn((("M0", 2), ("M2", 9)), signatures)
        self.assertIn(
            (("M0", 2), ("M1", 5), ("M2", 9)), signatures
        )
        # 跳过 M1 的解里，checks 只能包含两端都在的 (M0,M2)。
        skipped = next(
            match
            for match in matches
            if [a.marker_id for a in match.assignments] == ["M0", "M2"]
        )
        self.assertEqual(
            [(c.left_marker, c.right_marker) for c in skipped.checks],
            [("M0", "M2")],
        )

    def test_required_marker_cannot_be_skipped(self):
        session = linear_session("S", 100, 6)
        evidence = make_evidence(
            ["M0", "M1", "M2"],
            [(0, 1, 30.0), (1, 2, 40.0), (0, 2, 70.0)],
            0.08,
            0.12,
        )
        # 会话太短，放不下三个必选标记，无解（不允许悄悄跳过）。
        self.assertEqual(match_session(session, evidence), ())


class InterleavingTest(unittest.TestCase):
    def test_two_printers_one_receipt_interleaved_package(self):
        # 保全包里两台机器的会话交错排列，证据只能由其中一台解释。
        guilty = make_session(
            "printer-X",
            {1: 50, 2: 150, 3: 350, 4: 850, 5: 900},
        )
        innocent = make_session(
            "printer-Y",
            {1: 120, 2: 240, 3: 360, 4: 480, 5: 600},
        )
        # 真相：X 的行 2(150) -> 行 4(850)，700 步，距离 70，d=0.1。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 70.0)], 0.099, 0.101
        )
        result = match_evidence(evidence, [innocent, guilty])
        matched_ids = {match.session_id for match in result.sessions}
        self.assertEqual(matched_ids, {"printer-X"})
        # 收紧区间后只有 (行2 -> 行4) 这一组步距差恰好反推出 0.1。
        self.assertEqual(len(result.sessions), 1)
        match = result.sessions[0]
        self.assertEqual(
            [(a.line, a.steps) for a in match.assignments],
            [(2, 150), (4, 850)],
        )

    def test_both_printers_can_match_and_all_sessions_kept(self):
        # 两台机器在各自步距下都能解释同一张小票时，全部保留。
        session_a = make_session(
            "A", {1: 100, 2: 300, 3: 500}
        )
        session_b = make_session(
            "B", {1: 200, 2: 600, 3: 1000}
        )
        # A: 200 步 * 0.1 = 20；B: 400 步 * 0.05 = 20。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 20.0)], 0.04, 0.12
        )
        result = match_evidence(evidence, [session_b, session_a])
        matches_by_session: dict[str, list] = {}
        for match in result.sessions:
            matches_by_session.setdefault(match.session_id, []).append(match)
        self.assertEqual(
            sorted(matches_by_session), ["A", "B"]
        )
        steps_a = {
            match.step_per_move
            for match in matches_by_session["A"]
        }
        steps_b = {
            match.step_per_move
            for match in matches_by_session["B"]
        }
        self.assertIn(Fraction(1, 10), steps_a)
        self.assertIn(Fraction(1, 20), steps_b)


class FloatPrecisionTest(unittest.TestCase):
    def test_float_distances_use_exact_fraction_arithmetic(self):
        session = linear_session("S", 100, 6)

        # 整数距离：10.0 / 100 = 1/10，精确相容且残差为 0。
        evidence = make_evidence(
            ["M0", "M1"], [(0, 1, 10.0)], 0.05, 0.15
        )
        matches = match_session(session, evidence)
        self.assertTrue(matches)
        for match in matches:
            for check in match.checks:
                self.assertEqual(check.residual, Fraction(0))

        # 非整数距离 33.5：33.5/100 = 67/200 = 0.335 在 [0.2,0.5] 内，
        # 33.5/200 = 67/400 = 0.1675 在区间外；分数运算保证判定与复算精确。
        evidence2 = make_evidence(
            ["M0", "M1"], [(0, 1, 33.5)], 0.2, 0.5
        )
        matches2 = match_session(session, evidence2)
        step_deltas = {
            check.step_delta
            for match in matches2
            for check in match.checks
        }
        self.assertIn(100, step_deltas)
        self.assertNotIn(200, step_deltas)
        for match in matches2:
            self.assertEqual(match.checks[0].residual, Fraction(0))
            self.assertEqual(
                match.step_per_move, Fraction(67, 200)
            )


if __name__ == "__main__":
    unittest.main()
