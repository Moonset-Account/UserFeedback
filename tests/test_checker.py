"""取证核对器单元测试（本地合成数据，无外部依赖、无网络访问）。"""

import itertools
import os
import random
import sys
import unittest

# -I 隔离模式不把当前目录加入 sys.path，这里按测试文件位置引导到工作区根。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealed_number.checker import _advance_wheel
from sealed_number import (
    CheckResult,
    Impression,
    InconsistentRecordError,
    InvalidInputError,
    Replacement,
    Wheel,
    advance,
    analyze,
    simulate,
    step,
)


def brute_force_solve(wheels, impressions, gaps, replacements):
    """独立参照求解器：枚举初始状态与各段遗漏张数，逐次模拟压印/更换。

    返回 (可行状态序列列表, 可行距离集合)，每个可行序列给出每枚印记时的完整状态。
    """
    m = len(impressions)
    width = len(wheels)
    reps_by_interval = {i: [] for i in range(m)}
    for rep in replacements:
        interval = 0 if rep.after is None else rep.after + 1
        reps_by_interval[interval].append(rep)

    gap_options = [tuple(sorted(set(g))) if not isinstance(g, int) else (g,) for g in gaps]

    def matches(state, imp):
        for j, mark in enumerate(imp.marks):
            if mark is not None and wheels[j].ring[state[j]] != mark:
                return False
        return True

    feasible_tracks = []
    universe = list(itertools.product(*(range(w.size) for w in wheels)))
    for initial in universe:
        for combo in itertools.product(*gap_options):
            state = list(initial)
            for rep in reps_by_interval[0]:
                for idx, char in rep.reset.items():
                    state[idx] = wheels[idx].index_of(char)
            if not matches(tuple(state), impressions[0]):
                continue
            states = [tuple(state)]
            ok = True
            for i in range(1, m):
                for _ in range(combo[i - 1] + 1):
                    state = list(step(wheels, tuple(state)))
                for rep in reps_by_interval[i]:
                    for idx, char in rep.reset.items():
                        state[idx] = wheels[idx].index_of(char)
                if not matches(tuple(state), impressions[i]):
                    ok = False
                    break
                states.append(tuple(state))
            if ok:
                feasible_tracks.append((states, combo))
    return feasible_tracks


def expected_determined(wheels, tracks):
    """根据暴力解轨道推导每位必然字符与可能字符集合。"""
    if not tracks:
        return None
    m = len(tracks[0][0])
    width = len(wheels)
    determined, possibilities = [], []
    for i in range(m):
        det_row, poss_row = [], []
        for j in range(width):
            chars = sorted({wheels[j].ring[tr[0][i][j]] for tr in tracks},
                           key=lambda c: wheels[j].ring.index(c))
            poss_row.append(tuple(chars))
            det_row.append(chars[0] if len(chars) == 1 else None)
        determined.append(det_row)
        possibilities.append(poss_row)
    return determined, possibilities


def pair_locally_feasible(wheels, imp_a, imp_b, gap_choices, reps):
    """只看相邻两枚印记时，该局部间隔是否可行。"""
    width = len(wheels)
    marks_a = imp_a.marks if isinstance(imp_a, Impression) else tuple(imp_a)
    marks_b = imp_b.marks if isinstance(imp_b, Impression) else tuple(imp_b)
    universe = itertools.product(*(range(w.size) for w in wheels))
    for state in universe:
        if any(wheels[j].ring[state[j]] != mark
               for j, mark in enumerate(marks_a) if mark is not None):
            continue
        for g in gap_choices:
            moved = list(advance(wheels, state, g + 1))
            for rep in reps:
                for idx, char in rep.reset.items():
                    moved[idx] = wheels[idx].index_of(char)
            if all(mark is None or wheels[j].ring[moved[j]] == mark
                   for j, mark in enumerate(marks_b)):
                return True
    return False


class TestWheelAndAdvance(unittest.TestCase):
    def test_carry_arrival_semantics(self):
        # 环长 3，带动齿位 0：0->1（无）,1->2（无）,2->0（到达齿位，带动一次）
        w = Wheel(("a", "b", "c"), "a")
        self.assertEqual(_advance(w, 0, 1), (1, 0))
        self.assertEqual(_advance(w, 2, 1), (0, 1))
        self.assertEqual(_advance(w, 0, 3), (0, 1))
        self.assertEqual(_advance(w, 0, 6), (0, 2))
        # 起点停在齿位上不产生带动
        self.assertEqual(_advance(w, 0, 0), (0, 0))
        self.assertEqual(_advance(w, 1, 2), (0, 1))

    def test_carry_at_nonzero_tooth(self):
        # 带动齿位在中间：到达该齿位即带动，而不是回绕才带动
        w = Wheel(("a", "b", "c"), "b")
        self.assertEqual(_advance(w, 0, 1), (1, 1))   # 到达 b
        self.assertEqual(_advance(w, 1, 2), (0, 0))   # b->c->a，途中不经过 b
        self.assertEqual(_advance(w, 2, 2), (1, 1))   # c->a->b，到达一次 b
        self.assertEqual(_advance(w, 0, 4), (1, 2))   # 两次到达 b
        self.assertEqual(_advance(w, 1, 3), (1, 1))   # b->c->a->b，仅终点一次

    def test_step_ripple_chain(self):
        wheels = (Wheel(("0", "1"), "0"), Wheel(("0", "1"), "0"))
        self.assertEqual(step(wheels, (0, 0)), (1, 0))
        self.assertEqual(step(wheels, (1, 0)), (0, 1))
        self.assertEqual(step(wheels, (1, 1)), (0, 0))

    def test_advance_matches_stepwise_simulation(self):
        rng = random.Random(20261204)
        for _ in range(200):
            wheels = []
            for _ in range(rng.randint(1, 4)):
                ring = tuple(chr(65 + k) for k in range(rng.randint(2, 6)))
                wheels.append(Wheel(ring, rng.choice(ring)))
            wheels = tuple(wheels)
            sizes = [w.size for w in wheels]
            state = tuple(rng.randrange(s) for s in sizes)
            n = rng.randint(0, 300)
            self.assertEqual(advance(wheels, state, n),
                             simulate(wheels, state, n)[-1])

    def test_invalid_wheel(self):
        with self.assertRaises(InvalidInputError):
            Wheel(("a", "a"), "a")
        with self.assertRaises(InvalidInputError):
            Wheel(("a", "b"), "z")
        with self.assertRaises(InvalidInputError):
            Wheel((), "a")


def _advance(wheel, start, steps):
    # 测试内小帮手：直接复用内部闭式函数
    return _advance_wheel(wheel, start, steps)


class TestAnalyzeBasic(unittest.TestCase):
    def test_decimal_like_two_wheel_determination(self):
        wheels = (Wheel(tuple("0123456789"), "0"),
                  Wheel(tuple("0123456789"), "0"))
        # 两枚完全可读印记，相差恰好 12 次压印：00 -> 12
        result = analyze(wheels, [("0", "0"), ("2", "1")], [11])
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[0], ["0", "0"])
        self.assertEqual(result.determined[1], ["2", "1"])
        self.assertEqual(result.possible_impression_counts, (12,))

    def test_illegible_positions_become_determined(self):
        wheels = (Wheel(tuple("0123456789"), "0"),
                  Wheel(tuple("0123456789"), "0"))
        # 首枚完全不可读，第二枚读到 (3,1)（即 13）；间隔遗漏 12 => 前进 13 次
        result = analyze(wheels, [(None, None), ("3", "1")], [12])
        self.assertTrue(result.consistent)
        # 初始状态被唯一反推为 (0,0)
        self.assertEqual(result.determined[0], ["0", "0"])
        self.assertEqual(result.determined[1], ["3", "1"])

    def test_gap_uncertainty_yields_possibility_sets(self):
        wheels = (Wheel(tuple("0123456789"), "0"),)
        # 首枚读到 5，间隔可能遗漏 0 或 1 或 2 张 => 末位 6/7/8
        result = analyze(wheels, [("5",), (None,)], [(0, 1, 2)])
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[0], ["5"])
        self.assertIsNone(result.determined[1][0])
        self.assertEqual(result.possibilities[1][0], ("6", "7", "8"))
        self.assertEqual(result.possible_impression_counts, (1, 2, 3))

    def test_gap_distance_convention_g_plus_one(self):
        wheels = (Wheel(tuple("0123456789"), "0"),)
        result = analyze(wheels, [("0",), ("1",)], [0])
        self.assertTrue(result.consistent)
        self.assertEqual(result.possible_impression_counts, (1,))
        with self.assertRaises(InvalidInputError):
            # 两枚印记只应配一个间隔描述，多给即非法
            analyze(wheels, [("0",), ("1",)], [0, 0])
        # 单枚印记没有相邻间隔，空 gaps 合法且压印次数为 0
        single = analyze(wheels, [("0",)], [])
        self.assertEqual(single.possible_impression_counts, (0,))

    def test_impression_string_helper(self):
        wheels = (Wheel(tuple("0123456789"), "0"),)
        imps = [Impression.from_str("0"), Impression.from_str("*")]
        result = analyze(wheels, imps, [4])
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[1], ["5"])


class TestReplacement(unittest.TestCase):
    def test_replacement_resets_only_named_wheel(self):
        wheels = (Wheel(tuple("0123456789"), "0"),
                  Wheel(tuple("0123456789"), "0"))
        # 00 前进 5 次应为 05；然后把最低位重置为 9，高位保持 0；
        # 再前进 1 次：9->0 并带动高位 0->1，得 (0,1)。
        result = analyze(
            wheels,
            [("0", "0"), None, ("0", "1")],
            [4, 0],
            replacements=[Replacement({0: "9"}, after=0)],
        )
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[1], ["9", "0"])
        self.assertEqual(result.determined[2], ["0", "1"])

    def test_replacement_before_first_impression(self):
        wheels = (Wheel(tuple("AB"), "A"),)
        # 首枚之前把唯一轮重置为 B，无论真实初始状态如何，首枚必为 B
        result = analyze(
            wheels,
            [(None,)],
            [],
            replacements=[Replacement({0: "B"})],
        )
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[0], ["B"])

    def test_replacement_multiple_wheels_and_order(self):
        wheels = (Wheel(tuple("0123456789"), "0"),
                  Wheel(tuple("0123456789"), "0"))
        # 首枚前把两轮整体重置为 (7,4)；随后压印 1 次应到 (8,4)（无进位）。
        result = analyze(
            wheels,
            [(None, None), ("8", "4")],
            [0],
            replacements=[Replacement({0: "7", 1: "4"})],
        )
        self.assertTrue(result.consistent)
        # 更换发生在首枚之前且首枚不可读：首枚被重置值固定，第二段也固定
        self.assertEqual(result.determined[0], ["7", "4"])
        self.assertEqual(result.determined[1], ["8", "4"])


class TestInconsistency(unittest.TestCase):
    def test_directly_contradictory_impressions(self):
        wheels = (Wheel(tuple("0123456789"), "0"),)
        result = analyze(wheels, [("0",), ("5",)], [0])
        self.assertFalse(result.consistent)
        with self.assertRaises(InconsistentRecordError):
            result.raise_if_inconsistent()

    def test_local_pairs_feasible_but_globally_inconsistent(self):
        """题面要求：局部各自能前进到下一张，合起来却找不到共同初始状态。

        两轮均为 2 字符环，三枚印记都只固定高位轮为其齿位字符 x，
        每段遗漏 0 或 1 张（前进 1 或 2 次）。每个相邻局部都找得到走法，
        但 I1 的前向可达状态集与“能继续到达 I2”的反向状态集交集为空。
        """
        wheels = (Wheel(("a", "b"), "a"), Wheel(("x", "y"), "x"))
        imps = [
            (None, "x"),   # I0
            (None, "x"),   # I1
            (None, "x"),   # I2
        ]
        gaps = [(0, 1), (0, 1)]
        # 每个相邻局部必须可行
        self.assertTrue(pair_locally_feasible(wheels, imps[0], imps[1], (0, 1), []))
        self.assertTrue(pair_locally_feasible(wheels, imps[1], imps[2], (0, 1), []))
        result = analyze(wheels, imps, gaps)
        self.assertFalse(result.consistent)
        # 暴力枚举确认确实无全局解
        self.assertEqual(brute_force_solve(wheels, [Impression(i) for i in imps], gaps, []), [])

    def test_locally_inconsistent_pair_detected(self):
        wheels = (Wheel(("a", "b"), "a"), Wheel(("x", "y", "z"), "y"))
        imps = [(None, "x"), ("a", "z")]
        # d=1 或 2 时轮1 从 x 只能到 y 或 z(d=2: x->y 带动一次后停 y，再看实际计算)
        feasible = pair_locally_feasible(wheels, imps[0], imps[1], (0, 1), [])
        result = analyze(wheels, imps, [(0, 1)])
        self.assertEqual(result.consistent, feasible)
        self.assertFalse(result.consistent)


class TestFuzzAgainstBruteForce(unittest.TestCase):
    def test_random_instances_match_brute_force(self):
        """基于一条真实轨道采样的合成记录（保证至少存在一条解释）。"""
        rng = random.Random(77001)
        for trial in range(300):
            width = rng.randint(1, 4)
            wheels = []
            for _ in range(width):
                ring = tuple(chr(97 + k) for k in range(rng.randint(2, 5)))
                wheels.append(Wheel(ring, rng.choice(ring)))
            wheels = tuple(wheels)
            m = rng.randint(1, 4)
            # 先生成一条真实轨道，再在上面采样并随机遮挡
            state = tuple(rng.randrange(w.size) for w in wheels)
            impressions, gaps, replacements = [], [], []
            combo = [rng.randint(0, 4) for _ in range(m - 1)]
            reps_by_interval = {i: [] for i in range(m)}
            if rng.random() < 0.4 and width >= 1:
                idx = rng.randrange(width)
                reps_by_interval[0].append(
                    Replacement({idx: rng.choice(wheels[idx].ring)}))
            for rep in reps_by_interval[0]:
                for idx, char in rep.reset.items():
                    state = list(state)
                    state[idx] = wheels[idx].index_of(char)
                    state = tuple(state)
            states = [state]
            for i in range(1, m):
                state = advance(wheels, state, combo[i - 1] + 1)
                if rng.random() < 0.35:
                    idx = rng.randrange(width)
                    reps_by_interval[i].append(
                        Replacement({idx: rng.choice(wheels[idx].ring)}))
                    for idx2, char in reps_by_interval[i][-1].reset.items():
                        state = list(state)
                        state[idx2] = wheels[idx2].index_of(char)
                        state = tuple(state)
                states.append(state)
            for i, st in enumerate(states):
                marks = []
                for j in range(width):
                    marks.append(wheels[j].ring[st[j]] if rng.random() < 0.65 else None)
                impressions.append(tuple(marks))
            for c in combo:
                # 约一半概率把真实值扩成候选集合，制造不确定性
                if rng.random() < 0.5:
                    spread = rng.randint(1, 2)
                    gaps.append(tuple(sorted(set(max(0, c + d)
                                                 for d in range(-spread, spread + 1)))))
                else:
                    gaps.append(c)
            all_reps = [r for rs in reps_by_interval.values() for r in rs]

            result = analyze(wheels, impressions, gaps, all_reps)
            tracks = brute_force_solve(
                wheels, [Impression(i) for i in impressions], gaps, all_reps)
            if not tracks:
                self.assertFalse(result.consistent, msg=f"trial {trial} 漏判不相容")
                continue
            self.assertTrue(result.consistent, msg=f"trial {trial} 误判不相容")
            exp_det, exp_poss = expected_determined(wheels, tracks)
            self.assertEqual(result.determined, exp_det, msg=f"trial {trial} 必然位不符")
            self.assertEqual(result.possibilities, exp_poss, msg=f"trial {trial} 可能集不符")
            expected_counts = tuple(sorted({sum(c) + len(c) for _, c in tracks}))
            self.assertEqual(result.possible_impression_counts, expected_counts,
                             msg=f"trial {trial} 压印次数集合不符")

    def test_ungrounded_random_instances_including_inconsistent(self):
        """完全随机生成（不依托真实轨道），覆盖大量不相容实例与子区间查询。"""
        rng = random.Random(424242)
        for trial in range(250):
            width = rng.randint(1, 4)
            wheels = []
            for _ in range(width):
                ring = tuple(chr(65 + k) for k in range(rng.randint(2, 4)))
                wheels.append(Wheel(ring, rng.choice(ring)))
            wheels = tuple(wheels)
            m = rng.randint(2, 4)
            impressions = []
            for _ in range(m):
                marks = tuple(None if rng.random() < 0.5
                              else rng.choice(wheels[j].ring) for j in range(width))
                impressions.append(marks)
            gaps = []
            for _ in range(m - 1):
                if rng.random() < 0.5:
                    gaps.append(rng.randint(0, 3))
                else:
                    gaps.append(tuple(sorted(set(rng.randint(0, 3) for _ in range(2)))))
            replacements = []
            if rng.random() < 0.3:
                idx = rng.randrange(width)
                after = None if rng.random() < 0.4 else rng.randrange(m - 1)
                replacements.append(Replacement({idx: rng.choice(wheels[idx].ring)}, after))

            q_a = rng.randrange(m)
            q_b = rng.randrange(q_a, m)
            result = analyze(wheels, impressions, gaps, replacements, query=(q_a, q_b))
            tracks = brute_force_solve(
                wheels, [Impression(i) for i in impressions], gaps, replacements)
            if not tracks:
                self.assertFalse(result.consistent, msg=f"trial {trial} 漏判不相容")
                continue
            self.assertTrue(result.consistent, msg=f"trial {trial} 误判不相容")
            exp_det, exp_poss = expected_determined(wheels, tracks)
            self.assertEqual(result.determined, exp_det, msg=f"trial {trial} 必然位不符")
            self.assertEqual(result.possibilities, exp_poss, msg=f"trial {trial} 可能集不符")
            # 子区间压印次数：只累加 query 覆盖到的各段
            sub_counts = tuple(sorted({
                sum(combo[k] + 1 for k in range(q_a, q_b)) for _, combo in tracks
            }))
            self.assertEqual(result.possible_impression_counts, sub_counts,
                             msg=f"trial {trial} 子区间压印次数集合不符")

    def test_advance_identity_and_zero_gap(self):
        wheels = (Wheel(("p", "q"), "p"), Wheel(("r", "s", "t"), "s"))
        self.assertEqual(advance(wheels, (1, 2), 0), (1, 2))
        result = analyze(wheels, [("q", "t")], [])
        self.assertTrue(result.consistent)
        self.assertEqual(result.determined[0], ["q", "t"])
        self.assertEqual(result.possible_impression_counts, (0,))


class TestQueriesAndValidation(unittest.TestCase):
    def test_subrange_query_counts(self):
        wheels = (Wheel(tuple("0123456789"), "0"),)
        imps = [("0",), None, None]
        gaps = [(0, 1), (2, 3)]
        result = analyze(wheels, imps, gaps, query=(1, 2))
        self.assertTrue(result.consistent)
        # 第二段前进次数为 g+1，g ∈ {2,3}
        self.assertEqual(result.possible_impression_counts, (3, 4))
        full = analyze(wheels, imps, gaps)
        # 全程 = 两段之和：{1,2}+{3,4}
        self.assertEqual(full.possible_impression_counts, (4, 5, 6))

    def test_wheel_count_limits(self):
        wheels = [Wheel(("a", "b"), "a")] * 5
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [tuple([None] * 5)], [])

    def test_width_mismatch_and_unknown_char(self):
        wheels = (Wheel(("a", "b"), "a"),)
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a", "b")], [])
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("z",)], [])

    def test_gap_validation(self):
        wheels = (Wheel(("a", "b"), "a"),)
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [])  # 间隔数不匹配
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [(-1,)])
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [()])  # 空候选集

    def test_replacement_validation(self):
        wheels = (Wheel(("a", "b"), "a"),)
        with self.assertRaises(InvalidInputError):
            Replacement({}, after=0)
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [0],
                    replacements=[Replacement({0: "z"})])
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [0],
                    replacements=[Replacement({5: "a"})])
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [("a",), ("b",)], [0],
                    replacements=[Replacement({0: "a"}, after=7)])

    def test_empty_impressions(self):
        wheels = (Wheel(("a", "b"), "a"),)
        with self.assertRaises(InvalidInputError):
            analyze(wheels, [], [])

    def test_result_is_dataclass_style(self):
        wheels = (Wheel(("a", "b"), "a"),)
        result = analyze(wheels, [("a",)], [])
        self.assertIsInstance(result, CheckResult)
        self.assertEqual(result.query, (0, 0))


if __name__ == "__main__":
    unittest.main()
