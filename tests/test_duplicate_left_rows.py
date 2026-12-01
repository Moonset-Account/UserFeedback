"""题面明确要求的验证：

“检验只有两份相同的左表行才能区分的一组查询。”

本模块用三组本地合成查询对固定该性质，并断言库选出的最小反例恰好是
“左表同一候选取 2 份”的实例：

1. 最直接的袋投影 vs 去重投影（单表）：``L`` 一行重复两份时
   袋输出重数 2，``DISTINCT`` 输出 1；
2. 等值连接 + 投影 vs 连接投影后去重，左表带 ``(k,u)`` 唯一约束且
   ``u`` 为 NULL —— 同时验证“唯一约束允许多行含空键”，最小反例
   为向量 ``(L=2, R=1)``（总行数 3）；
3. 左外连接（右表键不匹配，左行被 NULL 补全）vs 对左外结果去重：
   最小反例为 ``(L=2, R=0)``（总行数 2），差异行含 NULL。

每组都逐向量核对：在任何“左表同一行少于两份”的前缀实例上两侧一致，
差异只在两份相同左表行出现时产生。
"""

import unittest

from bagquery import (
    Distinct,
    EquiJoin,
    LeftOuterJoin,
    Project,
    QueryDomain,
    Scan,
    TableSpec,
    check_equivalence,
    evaluate,
)
from bagquery.model import DiffEntry


class TestDuplicateLeftRowsOnly(unittest.TestCase):
    # ---- 场景 1：袋投影 vs 去重投影（最纯粹的“两份相同左表行”） ----------

    def test_crisp_projection_vs_distinct(self):
        domain = QueryDomain((
            TableSpec("L", ("v",), ((1,),), (2,)),
        ))
        q_bag = Project(Scan("L"), (0,))
        q_distinct = Distinct(Project(Scan("L"), (0,)))

        # 0 份与 1 份时两侧完全一致
        for vector in ((0,), (1,)):
            instance = domain.build_instance(vector)
            self.assertEqual(
                evaluate(q_bag, instance).bag,
                evaluate(q_distinct, instance).bag,
                msg=f"向量 {vector} 不应产生差异",
            )

        report = check_equivalence(domain, q_bag, q_distinct)
        self.assertFalse(report.equivalent)
        ce = report.counterexample
        self.assertEqual(ce.vector, (2,))
        self.assertEqual(ce.total_base_rows, 2)
        # 反例实例中确实是两份完全相同的左表行
        self.assertEqual(ce.instance["L"].bag.count((1,)), 2)
        self.assertEqual(
            ce.diff,
            (DiffEntry(row=(1,), q1_count=2, q2_count=1),),
        )
        # 边界检查覆盖全部 3 个向量，无约束过滤
        self.assertEqual(report.boundary.raw_vector_count, 3)
        self.assertEqual(report.boundary.evaluated_vector_count, 3)

    # ---- 场景 2：等值连接 + 空键唯一约束 --------------------------------

    def test_join_pair_requires_two_identical_left_rows_with_null_unique_key(self):
        left = TableSpec(
            name="L",
            columns=("k", "u", "a"),
            candidates=((1, None, "x"),),
            caps=(2,),
            nullable=frozenset({"u"}),
            unique_keys=(("k", "u"),),
        )
        right = TableSpec(
            name="R",
            columns=("k", "b"),
            candidates=((1, "y"),),
            caps=(1,),
        )
        domain = QueryDomain((left, right))

        joined = EquiJoin(Scan("L"), Scan("R"), ((0, 0),))
        # 连接输出模式 [L.k, L.u, L.a, R.k, R.b] -> L.a=2, R.b=4
        q_bag = Project(joined, (2, 4))
        q_distinct = Distinct(Project(joined, (2, 4)))

        # 空键唯一约束不得排除 (2,*) 向量：两份 (1,NULL,'x') 合法
        self.assertEqual(domain.constraint_problems_for_vector((2, 1)), ())
        self.assertEqual(domain.constraint_problems_for_vector((2, 0)), ())

        # 按枚举次序，CE 之前的所有向量两侧必须一致
        vectors = list(domain.iter_vectors())
        ce_vector = (2, 1)
        for vector in vectors:
            instance = domain.build_instance(vector)
            b1 = evaluate(q_bag, instance).bag
            b2 = evaluate(q_distinct, instance).bag
            if vector == ce_vector:
                self.assertNotEqual(b1, b2)
            else:
                self.assertEqual(b1, b2, msg=f"前缀向量 {vector} 意外出现差异")

        report = check_equivalence(domain, q_bag, q_distinct)
        self.assertFalse(report.equivalent)
        ce = report.counterexample
        self.assertEqual(ce.vector, (2, 1))
        self.assertEqual(ce.total_base_rows, 3)
        self.assertEqual(ce.vector_label, "(L#0=2, R#0=1)")
        self.assertEqual(
            ce.diff,
            (DiffEntry(row=("x", "y"), q1_count=2, q2_count=1),),
        )
        # 实例视图里左表行重数为 2、右表行重数为 1
        view = ce.instance_view()
        self.assertEqual(
            {item["row"][2]: item["multiplicity"] for item in view["L"]},
            {"x": 2},
        )
        self.assertEqual(
            [(item["row"], item["multiplicity"]) for item in view["R"]],
            [([1, "y"], 1)],
        )
        # 全部 6 个向量都合法并被求值（CE 恰为最后一个）
        self.assertEqual(report.boundary.raw_vector_count, 6)
        self.assertEqual(report.boundary.constraint_filtered_count, 0)
        self.assertEqual(report.boundary.evaluated_vector_count, 6)

    # ---- 场景 3：左外连接的 NULL 补全 vs 去重 ----------------------------

    def test_left_outer_pair_distinguishes_on_two_duplicate_unmatched_left_rows(self):
        left = TableSpec(
            name="L",
            columns=("k", "a"),
            candidates=((1, "x"),),
            caps=(2,),
        )
        # R 的键为 2，与 L 的键 1 不相等 -> 左行全部未匹配
        right = TableSpec(
            name="R",
            columns=("k", "b"),
            candidates=((2, "y"),),
            caps=(1,),
        )
        domain = QueryDomain((left, right))

        lo = LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),))
        # 输出模式 [L.k, L.a, R.k, R.b]，投影 (L.a=1, R.b=3)
        q_bag = Project(lo, (1, 3))
        q_distinct = Distinct(Project(lo, (1, 3)))

        # (1,1) 时两侧都是 ('x', None)×1，一致
        instance = domain.build_instance((1, 1))
        self.assertEqual(
            evaluate(q_bag, instance).bag.as_dict(),
            {("x", None): 1},
        )
        self.assertEqual(
            evaluate(q_distinct, instance).bag.as_dict(),
            {("x", None): 1},
        )

        report = check_equivalence(domain, q_bag, q_distinct)
        self.assertFalse(report.equivalent)
        ce = report.counterexample
        # 次序：(0,0),(0,1),(1,0),(1,1),(2,0),(2,1)；首个差异是 (2,0)
        self.assertEqual(ce.vector, (2, 0))
        self.assertEqual(ce.total_base_rows, 2)
        self.assertEqual(
            ce.diff,
            (DiffEntry(row=("x", None), q1_count=2, q2_count=1),),
        )
        # 反例中右表为空，差异完全由两份相同左表行造成
        self.assertEqual(ce.instance["R"].bag.total_count(), 0)
        self.assertEqual(ce.instance["L"].bag.count((1, "x")), 2)

    # ---- 反向对照：若左表上限只有 1，这组查询在整个域内等价 ---------------

    def test_same_pair_is_equivalent_when_left_cap_is_one(self):
        left = TableSpec(
            name="L", columns=("k", "a"), candidates=((1, "x"),), caps=(1,)
        )
        right = TableSpec(
            name="R", columns=("k", "b"), candidates=((1, "y"),), caps=(1,)
        )
        domain = QueryDomain((left, right))
        joined = EquiJoin(Scan("L"), Scan("R"), ((0, 0),))
        q_bag = Project(joined, (1, 3))
        q_distinct = Distinct(Project(joined, (1, 3)))
        report = check_equivalence(domain, q_bag, q_distinct)
        self.assertTrue(report.equivalent, msg=report.describe())
        self.assertEqual(report.boundary.valid_vector_count, 4)  # 2×2


if __name__ == "__main__":
    unittest.main()
