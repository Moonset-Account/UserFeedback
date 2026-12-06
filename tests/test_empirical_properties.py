"""经验性质测试（全部使用本地合成数据）。

包含一个与生产实现完全独立的朴素袋求值器（只算值、不算来源），
并对溯源结果做穷举复核：
  P1 执行器给出的多重度 == 朴素袋求值器的计数；
  P2 每个极小 witness：仅保留其中行时目标元组确实存在，
     且去掉其中任一编号后它不再是 witness（包含极小性）；
  P3 每个最小删除集合：删除后目标元组彻底消失，
     且集合中任一编号都是不可缺少的（极小性）；
  P4 witness_counts 的值之和等于多重度。
"""

import random
import unittest
from itertools import product

from ralgebra import (
    BagUnion,
    Base,
    Database,
    EquiJoin,
    Project,
    explain,
    inclusion_minimal,
)


# ---------------------------------------------------------------------------
# 独立朴素求值器：袋 = 列表；只处理值，完全不涉及行编号与溯源
# ---------------------------------------------------------------------------


def naive_eval(node, db):
    if isinstance(node, Base):
        return [list(r.values) for r in db.rows(node.relation)]
    if isinstance(node, Project):
        child = naive_eval(node.child, db)
        schema = node.child.schema(db)
        idx = [schema.index(c) for c in node.columns]
        return [[row[i] for i in idx] for row in child]
    if isinstance(node, BagUnion):
        return naive_eval(node.left, db) + naive_eval(node.right, db)
    if isinstance(node, EquiJoin):
        ls = node.left.schema(db)
        rs = node.right.schema(db)
        li = [ls.index(k) for k in node.left_keys]
        ri = [rs.index(k) for k in node.right_keys]
        keep = [i for i, c in enumerate(rs) if c not in node.right_keys]
        out = []
        for lrow, rrow in product(
            naive_eval(node.left, db), naive_eval(node.right, db)
        ):
            if all(lrow[a] == rrow[b] for a, b in zip(li, ri)):
                out.append(list(lrow) + [rrow[i] for i in keep])
        return out
    raise TypeError(node)


def naive_counts(node, db):
    counts = {}
    for row in naive_eval(node, db):
        key = tuple(row)
        counts[key] = counts.get(key, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# 穷举复核工具
# ---------------------------------------------------------------------------


def check_result_properties(test_case, node, db, target, result):
    # P1：与独立朴素求值器一致。
    expected = naive_counts(node, db).get(tuple(target), 0)
    test_case.assertEqual(result.multiplicity, expected)

    # P4：计数表之和等于多重度。
    test_case.assertEqual(sum(result.witness_counts.values()), result.multiplicity)

    if expected == 0:
        test_case.assertEqual(result.minimal_witnesses, ())
        test_case.assertEqual(result.minimal_deletions, ())
        return

    all_ids = set(db.row_ids())

    # P2：witness 充分性 + 包含极小性。
    for witness in result.minimal_witnesses:
        sub = db.restrict(witness)
        sub_count = naive_counts(node, sub).get(tuple(target), 0)
        test_case.assertGreaterEqual(
            sub_count, 1, f"witness {set(witness)} 无法支撑目标元组"
        )
        for rid in witness:
            smaller = witness - frozenset({rid})
            sub2 = db.restrict(smaller)
            test_case.assertEqual(
                naive_counts(node, sub2).get(tuple(target), 0),
                0,
                f"witness {set(witness)} 不是包含极小的",
            )

    # 极小 witness 族本身确实是全部 witness 计数键的包含极小化。
    test_case.assertEqual(
        set(result.minimal_witnesses),
        set(inclusion_minimal(result.witness_counts)),
    )

    # P3：删除集合的消失性 + 极小性。
    for deletion in result.minimal_deletions:
        sub = db.restrict(all_ids - deletion)
        test_case.assertEqual(
            naive_counts(node, sub).get(tuple(target), 0),
            0,
            f"删除集合 {set(deletion)} 未能让目标消失",
        )
        for rid in deletion:
            smaller = deletion - frozenset({rid})
            sub2 = db.restrict(all_ids - smaller)
            test_case.assertGreater(
                naive_counts(node, sub2).get(tuple(target), 0),
                0,
                f"删除集合 {set(deletion)} 不是极小的",
            )

    # 额外：每个删除集合与每个极小 witness 相交（击中定义）。
    for deletion in result.minimal_deletions:
        for witness in result.minimal_witnesses:
            test_case.assertTrue(deletion & witness)


class TestHandcraftedNestedRoundTrip(unittest.TestCase):
    def test_union_of_join_and_base_with_projection(self):
        # 三张同键表 A(x,y) / B(x,z) / C(x,w)：
        # (A join B on x) union C 要求同模式，因此先把连接投影成 (x,w) 风格
        # 的两列再与 C 袋并，最后投影到 x。
        db = Database(
            {"A": ["x", "y"], "B": ["x", "z"], "C": ["x", "w"]}
        )
        a1 = db.insert("A", (1, "a"))
        a2 = db.insert("A", (1, "a"))
        b1 = db.insert("B", (1, "b"))
        c1 = db.insert("C", (1, "c"))
        db.insert("C", (2, "c"))  # 不同 x，独立元组

        join = EquiJoin(Base("A"), Base("B"), ["x"])  # -> (x,y,z)
        # 袋并要求同模式，两侧统一投影到单列 (x) 后再并；
        # 连接侧的来源仍是 {a_i, b1}，C 侧仍是 {c_j}。
        plan = BagUnion(
            Project(join, ["x"]), Project(Base("C"), ["x"])
        )
        self.assertEqual(plan.schema(db), ["x"])

        full = plan.run(db)
        # x=1：连接贡献 2 条派生，C 贡献 1 条；x=2：仅 C。
        self.assertEqual(full[(1,)].multiplicity, 3)
        self.assertEqual(full[(2,)].multiplicity, 1)

        res1 = explain(plan, db, (1,))
        check_result_properties(self, plan, db, (1,), res1)
        # 手工断言 witness 结构。
        self.assertEqual(
            set(res1.minimal_witnesses),
            {
                frozenset({a1, b1}),
                frozenset({a2, b1}),
                frozenset({c1}),
            },
        )
        # 最小删除：删 b1 消灭两条连接派生 + 删 c1；
        # 或同时删 a1,a2（消灭连接）+ 删 c1。
        self.assertEqual(
            set(res1.minimal_deletions),
            {frozenset({b1, c1}), frozenset({a1, a2, c1})},
        )
        check_result_properties(self, plan, db, (2,), full[(2,)])

        # 对全部输出逐一复算并复核。
        for target in full:
            check_result_properties(self, plan, db, target, explain(plan, db, target))


class TestRandomizedRoundTrip(unittest.TestCase):
    def test_many_random_instances(self):
        rng = random.Random(20261207)
        plans = [
            lambda: Base("R"),
            lambda: Project(Base("R"), ["a"]),
            lambda: BagUnion(Base("R"), Base("R2")),
            lambda: EquiJoin(Base("R"), Base("S"), ["b"]),
            lambda: Project(
                EquiJoin(Base("R"), Base("S"), ["b"]), ["a", "c"]
            ),
            lambda: BagUnion(
                Project(Base("R"), ["a", "b"]),
                Project(Base("T"), ["a", "b"]),
            ),
            lambda: EquiJoin(Base("R"), Base("R2"), ["a", "b"]),
        ]

        for iteration in range(40):
            db = Database(
                {
                    "R": ["a", "b"],
                    "R2": ["a", "b"],
                    "S": ["b", "c"],
                    "T": ["a", "b"],
                }
            )
            for rel, width in (("R", 2), ("R2", 2), ("S", 2), ("T", 2)):
                for _ in range(rng.randint(0, 4)):
                    db.insert(
                        rel,
                        tuple(rng.randint(0, 2) for _ in range(width)),
                    )

            build_plan = plans[iteration % len(plans)]
            node = build_plan()
            full = node.run(db)
            naive = naive_counts(node, db)

            # 输出元组集合与朴素求值器完全一致。
            self.assertEqual(set(full), set(naive))
            for target, result in full.items():
                check_result_properties(self, node, db, target, result)

            # 随机撤回一些行后再次全量复核。
            ids = db.row_ids()
            rng.shuffle(ids)
            for rid in ids[: rng.randint(0, len(ids))]:
                # 找到该行所属表。
                owner = next(name for name in db.relation_names()
                             if rid in db.row_ids(name))
                db.delete(owner, rid)
            after = node.run(db)
            self.assertEqual(set(after), set(naive_counts(node, db)))
            for target, result in after.items():
                check_result_properties(self, node, db, target, result)
            # 已消失元组的复算结果为零证据。
            for vanished in set(naive) - set(after):
                gone = explain(node, db, vanished)
                check_result_properties(self, node, db, vanished, gone)


class TestSelfJoinRoundTrip(unittest.TestCase):
    def test_self_join_properties_on_random_data(self):
        rng = random.Random(424242)
        for _ in range(20):
            # 单列自连接：输出模式无歧义，且能覆盖同一行左右各用一次。
            db = Database({"E": ["k"]})
            for _ in range(rng.randint(1, 5)):
                db.insert("E", (rng.randint(0, 2),))
            node = EquiJoin(Base("E"), Base("E"), ["k"])
            full = node.run(db)
            self.assertEqual(set(full), set(naive_counts(node, db)))
            for target, result in full.items():
                check_result_properties(self, node, db, target, result)
                # 自连接不变量：任何 witness 内编号互不重复（集合语义）。
                for witness in result.witness_counts:
                    self.assertEqual(len(witness), len(set(witness)))


if __name__ == "__main__":
    unittest.main()
