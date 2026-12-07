"""release_review 的单元测试。

验证策略：
1. 针对性场景：正常偏序、并列组、锚点、唯一对应、无可行对应、阻止发布、
   错误输入、14 条上限等。
2. 随机交叉验证：对 n <= 7 的随机用例，暴力枚举全部 假名->实名 双射作为
   参照，与模块精确比对候选集合、状态、放行判定，并复核返回示例。
仅使用合成数据，离线运行。
"""

import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from release_review import (  # noqa: E402
    MAX_RECORDS,
    STATUS_AMBIGUOUS,
    STATUS_INFEASIBLE,
    STATUS_UNIQUE,
    check_correspondence,
    review_release,
)


# ----------------------------------------------------------------------
# 参照实现：暴力枚举全部双射
# ----------------------------------------------------------------------
def brute_force(records, constraints, groups, anchors):
    """返回 ({假名: 可能实名集合}, 可行双射数量)。"""
    rows = [p for g in groups for p in g]
    group_of = {}
    for gi, g in enumerate(groups):
        for p in g:
            group_of[p] = gi
    cands = {p: set() for p in rows}
    count = 0
    for perm in itertools.permutations(records):
        a = dict(zip(rows, perm))
        if any(a[p] != r for p, r in anchors.items()):
            continue
        gor = {a[p]: group_of[p] for p in rows}
        if any(gor[x] >= gor[y] for x, y in constraints):
            continue
        count += 1
        for p in rows:
            cands[p].add(a[p])
    return cands, count


def random_valid_assignment(rng, records, constraints, groups):
    """按分组线性扩展的贪心过程随机生成一个可行对应（可能失败返回 None）。"""
    n = len(records)
    index = {r: i for i, r in enumerate(records)}
    pred = [0] * n
    for a, b in constraints:
        pred[index[b]] |= 1 << index[a]
    for _ in range(n):
        for a, b in constraints:
            pred[index[b]] |= pred[index[a]]
    mask = 0
    assign = {}
    for g in groups:
        avail = [e for e in range(n) if not mask >> e & 1 and (pred[e] & ~mask) == 0]
        if len(avail) < len(g):
            return None
        chosen = rng.sample(avail, len(g))
        for p, e in zip(g, chosen):
            assign[p] = records[e]
            mask |= 1 << e
    return assign


def make_random_case(rng, n, anchor_mode):
    records = [f"r{i}" for i in range(n)]
    order = records[:]
    rng.shuffle(order)
    constraints = []
    density = rng.choice([0.0, 0.15, 0.3, 0.5])
    for i in range(n):
        for j in range(i + 1, n):
            if rng.random() < density:
                constraints.append((order[i], order[j]))
    pseudos = [f"p{i}" for i in range(n)]
    rng.shuffle(pseudos)
    groups = []
    i = 0
    while i < n:
        size = rng.randint(1, min(3, n - i))
        groups.append(pseudos[i:i + size])
        i += size
    anchors = {}
    if anchor_mode == "valid":
        for _ in range(50):
            a = random_valid_assignment(rng, records, constraints, groups)
            if a is not None:
                break
        else:
            a = None
        if a:
            for p in rng.sample(list(a), rng.randint(0, n // 2)):
                anchors[p] = a[p]
    elif anchor_mode == "random":
        reals = rng.sample(records, rng.randint(0, n // 2))
        for p, r in zip(rng.sample([f"p{i}" for i in range(n)], len(reals)), reals):
            anchors[p] = r
    return records, constraints, groups, anchors


# ----------------------------------------------------------------------
# 针对性场景
# ----------------------------------------------------------------------
class TestBasicScenarios(unittest.TestCase):
    def test_partial_order_candidates(self):
        records = ["a", "b", "c", "d"]
        constraints = [("a", "b")]
        groups = [["p1"], ["p2"], ["p3"], ["p4"]]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_AMBIGUOUS)
        # b 不能在第一行（a 必须更早）；a 不能在最后一行
        self.assertEqual(set(res.candidates["p1"]), {"a", "c", "d"})
        self.assertEqual(set(res.candidates["p4"]), {"b", "c", "d"})
        self.assertEqual(set(res.candidates["p2"]), {"a", "b", "c", "d"})
        self.assertEqual(set(res.candidates["p3"]), {"a", "b", "c", "d"})
        # 与暴力参照完全一致
        cands, count = brute_force(records, constraints, groups, {})
        self.assertGreater(count, 1)
        for p in res.candidates:
            self.assertEqual(set(res.candidates[p]), cands[p])

    def test_tied_group(self):
        records = ["a", "b", "c"]
        constraints = [("a", "b")]
        groups = [["p1", "p2"], ["p3"]]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_AMBIGUOUS)
        # 并列的两行候选相同；b 有前驱 a，不能落在第一组
        self.assertEqual(set(res.candidates["p1"]), {"a", "c"})
        self.assertEqual(res.candidates["p1"], res.candidates["p2"])
        # 最后一组只能是 b（a 需严格更早的组；c 在末行则 a、b 同组，冲突）
        self.assertEqual(res.candidates["p3"], ("b",))
        cands, _ = brute_force(records, constraints, groups, {})
        for p in res.candidates:
            self.assertEqual(set(res.candidates[p]), cands[p])

    def test_anchors_narrow_candidates(self):
        records = ["a", "b", "c", "d"]
        constraints = [("a", "b"), ("c", "d")]
        groups = [["p1"], ["p2"], ["p3"], ["p4"]]
        anchors = {"p2": "a"}
        res = review_release(records, constraints, groups, anchors)
        self.assertEqual(res.candidates["p2"], ("a",))
        # a 在第二行 => 第一行只能是无前驱的 c（d 的前驱 c 需严格更早）
        self.assertEqual(res.candidates["p1"], ("c",))
        # 余下 b、d 分列第三、四行
        self.assertEqual(set(res.candidates["p3"]), {"b", "d"})
        self.assertEqual(set(res.candidates["p4"]), {"b", "d"})
        cands, _ = brute_force(records, constraints, groups, anchors)
        for p in res.candidates:
            self.assertEqual(set(res.candidates[p]), cands[p])

    def test_anchor_inside_tied_group(self):
        records = ["a", "b", "c"]
        constraints = [("a", "c")]
        groups = [["p1", "p2"], ["p3"]]
        anchors = {"p1": "c"}
        res = review_release(records, constraints, groups, anchors)
        # c 被锚在并列组里 => a 不能再有更早的组 => 无可行对应？不：
        # a<c 要求 a 的组严格早于 c 的组，c 在第一组 => 不可行
        self.assertEqual(res.status, STATUS_INFEASIBLE)
        self.assertFalse(res.approved)
        self.assertEqual(res.examples, ())

    def test_unique_chain(self):
        records = ["a", "b", "c", "d"]
        constraints = [("a", "b"), ("b", "c"), ("c", "d")]
        groups = [["p1"], ["p2"], ["p3"], ["p4"]]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_UNIQUE)
        for p, r in zip(["p1", "p2", "p3", "p4"], records):
            self.assertEqual(res.candidates[p], (r,))
        # 唯一可识别 => 默认规定人数 2 下阻止发布
        self.assertFalse(res.approved)
        self.assertEqual(set(res.blocking_rows), {"p1", "p2", "p3", "p4"})
        # 规定人数为 1 时放行
        res1 = review_release(records, constraints, groups, min_candidates=1)
        self.assertTrue(res1.approved)
        self.assertEqual(len(res1.examples), 1)
        self.assertEqual(
            res1.examples[0], {"p1": "a", "p2": "b", "p3": "c", "p4": "d"}
        )

    def test_infeasible_cycle(self):
        records = ["a", "b"]
        constraints = [("a", "b"), ("b", "a")]
        groups = [["p1"], ["p2"]]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_INFEASIBLE)
        self.assertFalse(res.approved)
        self.assertEqual(res.candidates, {"p1": (), "p2": ()})
        self.assertEqual(res.examples, ())

    def test_infeasible_anchor_conflict(self):
        records = ["a", "b"]
        constraints = [("a", "b")]
        groups = [["p1"], ["p2"]]
        anchors = {"p1": "b"}  # b 在首行，a 无处可放
        res = review_release(records, constraints, groups, anchors)
        self.assertEqual(res.status, STATUS_INFEASIBLE)
        # 与唯一可识别明确区分
        self.assertNotEqual(res.status, STATUS_UNIQUE)
        self.assertEqual(res.examples, ())

    def test_infeasible_distinct_from_unique(self):
        # 同一批记录：约束成环时 infeasible；链式约束时 unique
        records = ["x", "y"]
        groups = [["q1"], ["q2"]]
        res_inf = review_release(records, [("x", "y"), ("y", "x")], groups)
        res_uni = review_release(records, [("x", "y")], groups)
        self.assertEqual(res_inf.status, STATUS_INFEASIBLE)
        self.assertEqual(res_uni.status, STATUS_UNIQUE)
        self.assertFalse(res_inf.approved)

    def test_blocking_rows(self):
        records = ["a", "b", "c"]
        constraints = [("a", "b")]
        groups = [["p1"], ["p2"], ["p3"]]
        anchors = {"p3": "b"}
        res = review_release(records, constraints, groups, anchors)
        self.assertEqual(res.status, STATUS_AMBIGUOUS)
        self.assertEqual(res.candidates["p3"], ("b",))
        self.assertEqual(set(res.candidates["p1"]), {"a", "c"})
        self.assertEqual(set(res.candidates["p2"]), {"a", "c"})
        self.assertFalse(res.approved)
        self.assertEqual(res.blocking_rows, ("p3",))
        # 放宽规定人数后放行
        res1 = review_release(records, constraints, groups, anchors, min_candidates=1)
        self.assertTrue(res1.approved)
        self.assertEqual(res1.blocking_rows, ())

    def test_min_candidates_boundary(self):
        # 每行恰有 2 个候选：min_candidates=2 放行，=3 阻止
        records = ["a", "b"]
        groups = [["p1", "p2"]]
        res2 = review_release(records, [], groups, min_candidates=2)
        self.assertTrue(res2.approved)
        res3 = review_release(records, [], groups, min_candidates=3)
        self.assertFalse(res3.approved)
        self.assertEqual(set(res3.blocking_rows), {"p1", "p2"})

    def test_two_examples_demonstrate_ambiguity(self):
        records = ["a", "b", "c"]
        constraints = [("a", "b")]
        groups = [["p1"], ["p2"], ["p3"]]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_AMBIGUOUS)
        self.assertEqual(len(res.examples), 2)
        ex1, ex2 = res.examples
        self.assertNotEqual(ex1, ex2)
        for ex in res.examples:
            self.assertTrue(
                check_correspondence(records, constraints, groups, None, ex)
            )
            # 示例与候选集合一致
            for p, r in ex.items():
                self.assertIn(r, res.candidates[p])

    def test_example_checker_rejects_bad_assignment(self):
        records = ["a", "b"]
        constraints = [("a", "b")]
        groups = [["p1"], ["p2"]]
        self.assertFalse(
            check_correspondence(
                records, constraints, groups, None, {"p1": "b", "p2": "a"}
            )
        )
        self.assertFalse(
            check_correspondence(
                records, constraints, groups, None, {"p1": "a", "p2": "a"}
            )
        )
        self.assertFalse(
            check_correspondence(
                records, constraints, groups, {"p1": "b"}, {"p1": "a", "p2": "b"}
            )
        )


class TestInputValidation(unittest.TestCase):
    def test_too_many_records(self):
        records = [f"r{i}" for i in range(MAX_RECORDS + 1)]
        groups = [[f"p{i}"] for i in range(MAX_RECORDS + 1)]
        with self.assertRaises(ValueError):
            review_release(records, [], groups)

    def test_duplicate_records(self):
        with self.assertRaises(ValueError):
            review_release(["a", "a"], [], [["p1"], ["p2"]])

    def test_unknown_record_in_constraint(self):
        with self.assertRaises(ValueError):
            review_release(["a"], [("a", "zzz")], [["p1"]])

    def test_pseudonym_count_mismatch(self):
        with self.assertRaises(ValueError):
            review_release(["a", "b"], [], [["p1"]])

    def test_duplicate_pseudonym(self):
        with self.assertRaises(ValueError):
            review_release(["a", "b"], [], [["p1", "p1"]])

    def test_anchor_unknown_names(self):
        with self.assertRaises(ValueError):
            review_release(["a"], [], [["p1"]], {"nope": "a"})
        with self.assertRaises(ValueError):
            review_release(["a"], [], [["p1"]], {"p1": "nope"})

    def test_anchor_not_one_to_one(self):
        with self.assertRaises(ValueError):
            review_release(
                ["a", "b"], [], [["p1"], ["p2"]], {"p1": "a", "p2": "a"}
            )

    def test_bad_min_candidates(self):
        with self.assertRaises(ValueError):
            review_release(["a"], [], [["p1"]], min_candidates=0)

    def test_single_record(self):
        res = review_release(["a"], [], [["p1"]])
        self.assertEqual(res.status, STATUS_UNIQUE)
        self.assertEqual(res.candidates, {"p1": ("a",)})
        self.assertEqual(res.examples, ({"p1": "a"},))


class TestMaxSize(unittest.TestCase):
    def test_fourteen_records_no_constraints(self):
        n = MAX_RECORDS
        records = [f"r{i}" for i in range(n)]
        groups = [[f"p{i}"] for i in range(n)]
        res = review_release(records, [], groups, min_candidates=n)
        self.assertEqual(res.status, STATUS_AMBIGUOUS)
        self.assertTrue(res.approved)
        for p in res.candidates:
            self.assertEqual(len(res.candidates[p]), n)
        self.assertEqual(len(res.examples), 2)
        for ex in res.examples:
            self.assertTrue(check_correspondence(records, [], groups, None, ex))

    def test_fourteen_records_full_chain_unique(self):
        n = MAX_RECORDS
        records = [f"r{i}" for i in range(n)]
        constraints = [(records[i], records[i + 1]) for i in range(n - 1)]
        groups = [[f"p{i}"] for i in range(n)]
        res = review_release(records, constraints, groups)
        self.assertEqual(res.status, STATUS_UNIQUE)
        for i in range(n):
            self.assertEqual(res.candidates[f"p{i}"], (records[i],))

    def test_fourteen_records_with_ties_and_anchors(self):
        n = MAX_RECORDS
        records = [f"r{i}" for i in range(n)]
        constraints = [(records[i], records[i + 1]) for i in range(0, n - 1, 2)]
        groups = [[f"p{i}", f"p{i + 1}"] for i in range(0, n, 2)]
        anchors = {"p0": "r0"}
        res = review_release(records, constraints, groups, anchors)
        self.assertEqual(res.candidates["p0"], ("r0",))
        self.assertIn(res.status, (STATUS_UNIQUE, STATUS_AMBIGUOUS))
        for ex in res.examples:
            self.assertTrue(
                check_correspondence(records, constraints, groups, anchors, ex)
            )


class TestRandomCrossCheck(unittest.TestCase):
    """对 n <= 7 的随机合成用例，与暴力枚举参照精确比对。"""

    def check_case(self, records, constraints, groups, anchors, min_candidates):
        res = review_release(
            records, constraints, groups, anchors, min_candidates=min_candidates
        )
        cands, count = brute_force(records, constraints, groups, anchors)
        if count == 0:
            self.assertEqual(res.status, STATUS_INFEASIBLE)
            self.assertFalse(res.approved)
            self.assertEqual(res.examples, ())
            for p in res.candidates:
                self.assertEqual(res.candidates[p], ())
            return
        # 候选集合精确一致
        for p, expected in cands.items():
            self.assertEqual(
                set(res.candidates[p]),
                expected,
                msg=f"行 {p} 候选不一致: {records=} {constraints=} {groups=} {anchors=}",
            )
        # 状态一致
        if all(len(v) == 1 for v in cands.values()):
            self.assertEqual(res.status, STATUS_UNIQUE)
            self.assertEqual(len(res.examples), 1)
        else:
            self.assertEqual(res.status, STATUS_AMBIGUOUS)
            self.assertEqual(len(res.examples), 2)
            self.assertNotEqual(res.examples[0], res.examples[1])
        # 放行判定一致
        expect_approved = all(len(v) >= min_candidates for v in cands.values())
        self.assertEqual(res.approved, expect_approved)
        self.assertEqual(
            set(res.blocking_rows),
            {p for p, v in cands.items() if len(v) < min_candidates},
        )
        # 示例可复核
        for ex in res.examples:
            self.assertTrue(
                check_correspondence(records, constraints, groups, anchors, ex)
            )

    def test_random_cases(self):
        rng = random.Random(20261208)
        for trial in range(60):
            n = rng.randint(2, 7)
            anchor_mode = rng.choice(["none", "valid", "random"])
            records, constraints, groups, anchors = make_random_case(
                rng, n, anchor_mode
            )
            min_candidates = rng.randint(1, 4)
            with self.subTest(trial=trial, n=n, mode=anchor_mode):
                self.check_case(
                    records, constraints, groups, anchors, min_candidates
                )


if __name__ == "__main__":
    unittest.main()
