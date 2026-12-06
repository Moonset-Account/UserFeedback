"""等值连接、自连接、多键连接与嵌套计划。"""

import unittest

from ralgebra import (
    BagUnion,
    Base,
    Database,
    EquiJoin,
    Project,
    explain,
)


class TestEquiJoin(unittest.TestCase):
    def setUp(self):
        # R(a,b), S(b,c)：连接键 b（右表连接键输出时不重复）。
        self.db = Database({"R": ["a", "b"], "S": ["b", "c"]})
        self.r1 = self.db.insert("R", (1, 10))
        self.r2 = self.db.insert("R", (1, 10))  # 同值不同来源
        self.r3 = self.db.insert("R", (2, 10))
        self.s1 = self.db.insert("S", (10, 90))
        self.s2 = self.db.insert("S", (10, 91))
        self.s3 = self.db.insert("S", (20, 99))  # 永不匹配

    def test_join_schema_and_bag_product(self):
        plan = EquiJoin(Base("R"), Base("S"), ["b"])
        self.assertEqual(plan.schema(self.db), ["a", "b", "c"])
        results = plan.run(self.db)
        # 3 行 R(键10) x 2 行 S(键10) = 6 条派生，其中 (1,10,90) 两条。
        self.assertEqual(
            sorted(results),
            [(1, 10, 90), (1, 10, 91), (2, 10, 90), (2, 10, 91)],
        )
        target = results[(1, 10, 90)]
        self.assertEqual(target.multiplicity, 2)
        self.assertEqual(
            set(target.minimal_witnesses),
            {frozenset({self.r1, self.s1}), frozenset({self.r2, self.s1})},
        )
        # 删掉 s1 即可同时消灭两条派生；或删掉 r1 与 r2。
        self.assertEqual(
            set(target.minimal_deletions),
            {frozenset({self.s1}), frozenset({self.r1, self.r2})},
        )

    def test_join_witness_is_union_of_both_sides(self):
        plan = EquiJoin(Base("R"), Base("S"), ["b"])
        res = explain(plan, self.db, (2, 10, 91))
        self.assertEqual(res.multiplicity, 1)
        self.assertEqual(res.minimal_witnesses, (frozenset({self.r3, self.s2}),))
        self.assertEqual(
            res.minimal_deletions, (frozenset({self.r3}), frozenset({self.s2}))
        )

    def test_non_matching_keys_produce_nothing(self):
        plan = EquiJoin(Base("R"), Base("S"), ["b"])
        results = plan.run(self.db)
        # s3 的键 20 在 R 中无匹配，因此 (2,10,99) 不可能出现。
        self.assertNotIn((2, 10, 99), results)
        res = explain(plan, self.db, (2, 10, 99))
        self.assertFalse(res.exists())

    def test_multi_key_join(self):
        db = Database({"R": ["k1", "k2", "v"], "S": ["k1", "k2", "w"]})
        a = db.insert("R", (1, 2, "a"))
        db.insert("R", (1, 3, "b"))  # k2 不同，不应连接
        c = db.insert("S", (1, 2, "c"))
        plan = EquiJoin(Base("R"), Base("S"), ["k1", "k2"])
        self.assertEqual(plan.schema(db), ["k1", "k2", "v", "w"])
        results = plan.run(db)
        self.assertEqual(set(results), {(1, 2, "a", "c")})
        self.assertEqual(
            results[(1, 2, "a", "c")].minimal_witnesses,
            (frozenset({a, c}),),
        )

    def test_explicit_left_and_right_key_names(self):
        db = Database({"R": ["a", "b"], "S": ["x", "c"]})
        rid = db.insert("R", (1, 10))
        sid = db.insert("S", (10, 90))
        plan = EquiJoin(Base("R"), Base("S"), ["b"], ["x"])
        self.assertEqual(plan.schema(db), ["a", "b", "c"])
        results = plan.run(db)
        self.assertEqual(set(results), {(1, 10, 90)})
        self.assertEqual(
            results[(1, 10, 90)].minimal_witnesses, (frozenset({rid, sid}),)
        )


class TestSelfJoin(unittest.TestCase):
    def test_same_row_used_on_both_sides_counts_once_in_witness(self):
        # E(k) 自连接：同一行可左右各用一次；witness 是集合，编号只出现一次。
        db = Database({"E": ["k"]})
        e1 = db.insert("E", (7,))
        e2 = db.insert("E", (7,))
        plan = EquiJoin(Base("E"), Base("E"), ["k"])
        self.assertEqual(plan.schema(db), ["k"])
        results = plan.run(db)
        res = results[(7,)]
        # 2 x 2 = 4 条派生。
        self.assertEqual(res.multiplicity, 4)
        # 极小 witness：{e1}（同一行左右各用一次）与 {e2}；
        # {e1,e2} 被包含，不是极小 witness，但仍贡献 2 条派生。
        self.assertEqual(
            set(res.minimal_witnesses), {frozenset({e1}), frozenset({e2})}
        )
        self.assertEqual(res.witness_counts[frozenset({e1})], 1)
        self.assertEqual(res.witness_counts[frozenset({e2})], 1)
        self.assertEqual(res.witness_counts[frozenset({e1, e2})], 2)
        # 两个极小 witness {e1} 与 {e2} 互不相交：要让元组彻底消失，
        # 删除集必须同时击中两者，唯一的极小删除集合是 {e1, e2}。
        # （单独删 e1 后，e2 那行左右各用一次的派生仍然存在。）
        self.assertEqual(
            res.minimal_deletions, (frozenset({e1, e2}),)
        )

    def test_self_join_deletion_by_single_id_kills_both_usages(self):
        db = Database({"E": ["k"]})
        e1 = db.insert("E", (7,))
        db.insert("E", (7,))
        plan = EquiJoin(Base("E"), Base("E"), ["k"])
        db.delete("E", e1)
        results = plan.run(db)
        # 只剩一行时自连接仅剩 1 条派生（该行左右各一次）。
        self.assertEqual(results[(7,)].multiplicity, 1)
        self.assertEqual(results[(7,)].minimal_witnesses, (frozenset({e1 + 1}),))

    def test_nested_project_of_join(self):
        db = Database({"R": ["a", "b"], "S": ["b", "c"]})
        db.insert("R", (1, 10))
        db.insert("R", (1, 10))
        db.insert("S", (10, 90))
        plan = Project(EquiJoin(Base("R"), Base("S"), ["b"]), ["a", "c"])
        self.assertEqual(plan.schema(db), ["a", "c"])
        results = plan.run(db)
        self.assertEqual(results[(1, 90)].multiplicity, 2)

    def test_join_inside_union(self):
        db = Database(
            {"R": ["a", "b"], "S": ["b", "c"], "T": ["a", "b", "c"]}
        )
        r1 = db.insert("R", (1, 10))
        s1 = db.insert("S", (10, 90))
        t1 = db.insert("T", (1, 10, 90))
        join = EquiJoin(Base("R"), Base("S"), ["b"])
        plan = BagUnion(join, Base("T"))
        results = plan.run(db)
        res = results[(1, 10, 90)]
        self.assertEqual(res.multiplicity, 2)
        self.assertEqual(
            set(res.minimal_witnesses),
            {frozenset({r1, s1}), frozenset({t1})},
        )
        self.assertEqual(
            set(res.minimal_deletions),
            {
                frozenset({r1, t1}),
                frozenset({s1, t1}),
            },
        )


if __name__ == "__main__":
    unittest.main()
