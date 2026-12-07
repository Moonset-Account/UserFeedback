"""准入库行为场景测试：正常准入、边界、交错收窄、隐私拒绝证据、不自洽分流。

所有数据均为本地合成小数据；每条断言都可由实际执行复现。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from median_gate import (  # noqa: E402
    DataRoom,
    Decision,
    MedianGateError,
    MedianQuery,
    Status,
    evaluate,
)
from support import brute_worlds, query_holds  # noqa: E402

DOMAIN = [0, 1, 2]
PERSONS = ["a", "b", "c", "d"]
GROUPS = {
    "bc": ("b", "c"),
    "cd": ("c", "d"),
    "abcd": ("a", "b", "c", "d"),
    "ab": ("a", "b"),
}
# 手工构造的交错序列：前三条历史逐步收窄受保护者 a，第四条候选将其锁定。
HISTORY_3 = (("bc", 0), ("cd", 0), ("abcd", 1))
LOCK_CANDIDATE = ("ab", 2)


class CuratedInterleavingLockTests(unittest.TestCase):
    """题面主场景：重叠子群交错 + 累计收窄 -> 候选锁定受保护者 -> 拒绝。"""

    def test_full_sequence_via_stateful_room(self):
        room = DataRoom(DOMAIN, PERSONS, GROUPS, protected=["a"])

        d1 = room.submit(("bc", 0))
        self.assertTrue(d1.accepted)
        self.assertEqual(room.answers, (("bc", 0),))
        # a 不在 bc 组，发布前后仍为整个值域。
        self.assertEqual(d1.before_possible["a"], (0, 1, 2))
        self.assertEqual(d1.after_possible["a"], (0, 1, 2))

        d2 = room.submit(("cd", 0))
        self.assertTrue(d2.accepted)
        self.assertEqual(room.answers, (("bc", 0), ("cd", 0)))
        self.assertEqual(d2.after_possible["a"], (0, 1, 2))

        d3 = room.submit(("abcd", 1))
        self.assertTrue(d3.accepted)
        self.assertEqual(room.answers, HISTORY_3)
        # 第三条答复把 a 从 {0,1,2} 收窄到 {1,2}，但仍有歧义 -> 放行。
        self.assertEqual(d3.before_possible["a"], (0, 1, 2))
        self.assertEqual(d3.after_possible["a"], (1, 2))
        self.assertEqual(d3.locked_protected, ())

        d4 = room.submit(LOCK_CANDIDATE)
        self.assertIsInstance(d4, Decision)
        self.assertEqual(d4.status, Status.REJECTED_PRIVACY)
        self.assertEqual(d4.reason_code, "protected_person_locked")
        self.assertEqual(d4.locked_protected, ("a",))

        info = d4.locked[0]
        self.assertEqual(info.person, "a")
        self.assertEqual(info.before_values, (1, 2))
        self.assertEqual(info.after_value, 2)

        # 拒绝后状态完全保留：历史仍是前三答，候选未被记入。
        self.assertEqual(room.answers, HISTORY_3)
        self.assertEqual(room.history, tuple(MedianQuery(g, v) for g, v in HISTORY_3))

        # 重复提交同一候选得到完全相同的拒绝，且状态依旧不变。
        d4_again = room.submit(LOCK_CANDIDATE)
        self.assertEqual(d4_again.status, Status.REJECTED_PRIVACY)
        self.assertEqual(d4_again.locked_protected, ("a",))
        self.assertEqual(room.answers, HISTORY_3)

    def test_rejection_returns_two_feasible_before_assignments(self):
        d = evaluate(DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE, protected=["a"])
        self.assertEqual(d.status, Status.REJECTED_PRIVACY)

        # 公开前两个可行赋值：恰好两条（该历史下可行世界很多，但接口只给前两个）。
        self.assertEqual(len(d.before_assignments), 2)
        oracle_before = brute_worlds(PERSONS, DOMAIN, GROUPS, HISTORY_3)
        self.assertEqual(d.before_assignments, tuple(oracle_before[:2]))
        for world in d.before_assignments:
            self.assertTrue(all(query_holds(world, GROUPS, q) for q in HISTORY_3))
            # 规范前两个世界里 a=b=1，本身并不满足候选 ab=2（候选是发布后的新约束）。
            self.assertFalse(query_holds(world, GROUPS, LOCK_CANDIDATE))

        # 两条规范前两赋值在本场景恰好都取 a=1（枚举顺序所致），
        # 因此锁定证据另外给出一对分别令 a=1 / a=2 的发布前见证赋值。
        witnesses = d.locked[0].witness_assignments
        self.assertEqual(len(witnesses), 2)
        a_values = {w["a"] for w in witnesses}
        self.assertEqual(a_values, {1, 2})
        for world in witnesses:
            self.assertTrue(all(query_holds(world, GROUPS, q) for q in HISTORY_3))

    def test_after_possible_sets_match_brute_force(self):
        d = evaluate(DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE, protected=["a"])
        after_worlds = brute_worlds(
            PERSONS, DOMAIN, GROUPS, list(HISTORY_3) + [LOCK_CANDIDATE]
        )
        self.assertTrue(after_worlds)
        for p in PERSONS:
            expected = tuple(sorted({w[p] for w in after_worlds}))
            self.assertEqual(d.after_possible[p], expected)
        # 锁定结论与独立 oracle 一致：候选后 a、b、d 都从多值变为单值，
        # 但只有 a 在受保护集合中，故决策只报告 a。
        math_locked = [
            p for p in PERSONS
            if len(d.before_possible[p]) > 1 and len(d.after_possible[p]) == 1
        ]
        self.assertEqual(math_locked, ["a", "b", "d"])
        self.assertEqual(d.locked_protected, ("a",))


class InconsistentCandidateTests(unittest.TestCase):
    def test_contradictory_candidate_is_separately_reported(self):
        # 已有 abcd 中位数=1（HISTORY_3 第三条），再要求同一组中位数=2，矛盾。
        d = evaluate(DOMAIN, PERSONS, GROUPS, HISTORY_3, ("abcd", 2), protected=["a"])
        self.assertEqual(d.status, Status.INCONSISTENT)
        self.assertEqual(d.reason_code, "candidate_contradicts_history")
        self.assertIsNone(d.after_possible)
        self.assertEqual(d.locked, ())
        # 仍给出发布前可行赋值与发布前可能集，便于说明。
        self.assertEqual(len(d.before_assignments), 2)
        self.assertIn("不自洽", d.message)

        room = DataRoom(DOMAIN, PERSONS, GROUPS, protected=["a"], history=HISTORY_3)
        before = room.answers
        result = room.submit(("abcd", 2))
        self.assertEqual(result.status, Status.INCONSISTENT)
        self.assertEqual(room.answers, before)  # 状态不变

    def test_out_of_domain_candidate_is_inconsistent(self):
        d = evaluate(DOMAIN, PERSONS, GROUPS, [], ("ab", 9), protected=["a"])
        self.assertEqual(d.status, Status.INCONSISTENT)
        self.assertEqual(d.reason_code, "candidate_value_out_of_domain")
        self.assertIsNone(d.after_possible)
        self.assertIn("不在有限值域", d.message)

    def test_same_group_two_different_answers_without_history_chain(self):
        groups = {"g": ("a", "b", "c")}
        room = DataRoom([0, 1], ["a", "b", "c"], groups, protected=["a"])
        self.assertTrue(room.submit(("g", 0)).accepted)
        d = room.submit(("g", 1))  # 同一 3 人组 lower median 不可能既是 0 又是 1
        self.assertEqual(d.status, Status.INCONSISTENT)
        self.assertEqual(room.answers, (("g", 0),))

    def test_duplicate_same_answer_is_accepted_idempotent(self):
        room = DataRoom(DOMAIN, PERSONS, GROUPS, protected=["a"], history=[("bc", 0)])
        d = room.submit(("bc", 0))
        self.assertTrue(d.accepted)
        self.assertEqual(room.answers, (("bc", 0), ("bc", 0)))
        self.assertEqual(d.before_possible, d.after_possible)


class BoundaryAndProtectionPolicyTests(unittest.TestCase):
    def test_singleton_subgroup_locks_protected_and_is_rejected(self):
        # 边界：单人子群的中位数就是本人值；空历史下 a 原本可任取 0/1/2，
        # 候选 ("solo_a", 1) 会直接锁定受保护者 a -> 拒绝。
        groups = {"solo_a": ("a",), "other": ("b", "c")}
        d = evaluate(DOMAIN, PERSONS, groups, [], ("solo_a", 1), protected=["a"])
        self.assertEqual(d.status, Status.REJECTED_PRIVACY)
        self.assertEqual(d.locked_protected, ("a",))
        self.assertEqual(d.before_possible["a"], (0, 1, 2))
        self.assertEqual(d.after_possible["a"], (1,))
        # 两条见证赋值确实是发布前世界且 a 取不同值。
        w = d.locked[0].witness_assignments
        self.assertEqual({x["a"] for x in w}, {0, 2})

    def test_singleton_domain_protected_already_single_is_accepted(self):
        # 值域只有一个值时，所有人发布前就只有一个可能值，不满足“原本有歧义”。
        groups = {"g": ("a", "b")}
        d = evaluate([7], ["a", "b"], groups, [], ("g", 7), protected=["a", "b"])
        self.assertTrue(d.accepted)
        self.assertEqual(d.locked, ())

    def test_protected_already_singleton_before_is_not_rejected(self):
        # 历史已通过（在同一门禁下）把 c 锁定为 0：这里直接构造历史状态，
        # 候选再约束包含 c 的组；c 发布前已唯一，不属于“原本有歧义”。
        groups = {"solo_c": ("c",), "abcd": ("a", "b", "c", "d")}
        history = [("solo_c", 0)]
        d = evaluate(
            DOMAIN, PERSONS, groups, history, ("abcd", 0), protected=["c"]
        )
        # c 发布前即为 (0,)；候选后仍为 (0,)，不触发锁定拒绝。
        self.assertNotEqual(d.status, Status.REJECTED_PRIVACY)
        self.assertEqual(d.before_possible["c"], (0,))
        self.assertEqual(d.after_possible["c"], (0,))

    def test_ambiguous_protected_that_stays_ambiguous_is_accepted(self):
        # 候选只收窄但不锁定受保护者 a：接受。
        groups = {"abc": ("a", "b", "c")}
        d = evaluate(DOMAIN, PERSONS, groups, [], ("abc", 1), protected=["a"])
        self.assertTrue(d.accepted)
        self.assertGreater(len(d.before_possible["a"]), 1)
        self.assertGreater(len(d.after_possible["a"]), 1)
        self.assertEqual(d.locked, ())

    def test_locking_non_protected_person_is_allowed(self):
        # 复用主场景历史与候选，但受保护者只设 c（c 发布前已恒为 0）；
        # 候选实际锁定 a、b、d，但他们都不在受保护集合 -> 放行。
        d = evaluate(
            DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE, protected=["c"]
        )
        self.assertTrue(d.accepted)
        self.assertEqual(d.locked, ())
        # 对照：保护 a 时必须拒绝。
        d2 = evaluate(
            DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE, protected=["a", "c"]
        )
        self.assertEqual(d2.status, Status.REJECTED_PRIVACY)
        self.assertEqual(d2.locked_protected, ("a",))

    def test_default_protected_is_everyone(self):
        d = evaluate(DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE)
        self.assertEqual(d.status, Status.REJECTED_PRIVACY)
        # 默认全体受保护：a、b、d 均由多值变单值（c 发布前已是 0）。
        self.assertEqual(d.locked_protected, ("a", "b", "d"))


class EvenGroupLowerMedianTests(unittest.TestCase):
    def test_even_group_uses_lower_middle_not_upper(self):
        # 4 人组取值排序后 [0, 1, 2, 2]：较低中位数（下标1）=1，
        # 较高中位数（下标2）=2。候选答复 1 必须自洽，答复 2 必须不自洽。
        persons = ["x1", "x2", "x3", "x4"]
        groups = {"g4": tuple(persons)}
        d_lower = evaluate(DOMAIN, persons, groups, [], ("g4", 1))
        self.assertTrue(d_lower.accepted)
        worlds = brute_worlds(persons, DOMAIN, groups, [("g4", 1)])
        self.assertTrue(any(sorted(w[p] for p in persons) == [0, 1, 2, 2]
                            for w in worlds))

        d_upper = evaluate(DOMAIN, persons, groups, [], ("g4", 2))
        self.assertTrue(d_upper.accepted)  # 答 2 本身也可能（如 [0,2,2,2]）
        # 但 [0,1,2,2] 这个世界的较低中位数是 1，不能满足答复 2：
        self.assertFalse(
            any(sorted(w[p] for p in persons) == [0, 1, 2, 2]
                for w in brute_worlds(persons, DOMAIN, groups, [("g4", 2)]))
        )

        # 同一历史下先答 1 再答 2 必然矛盾（同组 lower median 唯一）。
        room = DataRoom(DOMAIN, persons, groups)
        self.assertTrue(room.submit(("g4", 1)).accepted)
        d = room.submit(("g4", 2))
        self.assertEqual(d.status, Status.INCONSISTENT)


class StructuralValidationTests(unittest.TestCase):
    def test_unknown_group_raises(self):
        with self.assertRaises(MedianGateError):
            evaluate(DOMAIN, PERSONS, GROUPS, [], ("nope", 1))

    def test_unknown_person_in_group_raises(self):
        bad_groups = {"g": ("a", "zzz")}
        with self.assertRaises(MedianGateError):
            evaluate(DOMAIN, PERSONS, bad_groups, [], ("g", 0))

    def test_empty_domain_raises(self):
        with self.assertRaises(MedianGateError):
            evaluate([], PERSONS, GROUPS, [], ("ab", 0))

    def test_empty_group_raises(self):
        with self.assertRaises(MedianGateError):
            DataRoom(DOMAIN, PERSONS, {"empty": ()})

    def test_unknown_protected_raises(self):
        with self.assertRaises(MedianGateError):
            evaluate(DOMAIN, PERSONS, GROUPS, [], ("ab", 0), protected=["ghost"])

    def test_history_out_of_domain_raises(self):
        with self.assertRaises(MedianGateError):
            evaluate(DOMAIN, PERSONS, GROUPS, [("ab", 99)], ("ab", 0))

    def test_bad_query_shape_raises(self):
        with self.assertRaises(MedianGateError):
            evaluate(DOMAIN, PERSONS, GROUPS, [], 12345)


class ResultShapeTests(unittest.TestCase):
    def test_decision_to_dict_is_json_friendly(self):
        import json

        d = evaluate(DOMAIN, PERSONS, GROUPS, HISTORY_3, LOCK_CANDIDATE, protected=["a"])
        payload = d.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("rejected_privacy", text)
        self.assertEqual(payload["locked_protected"], ["a"])
        # DataRoom.snapshot 同样可序列化。
        room = DataRoom(DOMAIN, PERSONS, GROUPS, protected=["a"], history=HISTORY_3)
        json.dumps(room.snapshot(), ensure_ascii=False)

    def test_query_accepts_mapping_and_object_forms(self):
        d1 = evaluate(DOMAIN, PERSONS, GROUPS,
                      [MedianQuery("bc", 0)],
                      {"group": "cd", "value": 0},
                      protected=["a"])
        self.assertTrue(d1.accepted)
        self.assertEqual(d1.history[0], MedianQuery("bc", 0))

    def test_string_ordered_domain_supported(self):
        # 值域不必是整数：只要按从低到高给出可哈希、互不相同的序列即可，
        # 求解内部统一使用位次。
        d = evaluate(
            ["low", "mid", "high"], ["a", "b"], {"g": ("a", "b")},
            [], ("g", "mid"), protected=["a"],
        )
        self.assertTrue(d.accepted)
        # n=2 取较低中位数（=域顺序较小者）：min(a,b)=mid
        # => 两人都不低于 mid，且至少一人等于 mid；每人仍可取 mid/high。
        self.assertEqual(d.before_possible["a"], ("low", "mid", "high"))
        self.assertEqual(d.after_possible["a"], ("mid", "high"))
        self.assertEqual(d.after_possible["b"], ("mid", "high"))
        self.assertEqual(d.locked, ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
