"""较大的支持集合被更小集合包含时的极小性与多重度贡献。"""

import unittest

from ralgebra import Base, Database, EquiJoin, Project, minimal_hitting_sets


class TestContainment(unittest.TestCase):
    def test_larger_support_contributes_multiplicity_but_not_minimal(self):
        # R(a): 两行 a=1；S(b): 两行 b=2。
        # 笛卡尔式等值（不同键名，通过投影对齐成自然连接）。
        db = Database({"R": ["a"], "S": ["a"]})
        r1 = db.insert("R", (1,))
        r2 = db.insert("R", (1,))
        s1 = db.insert("S", (1,))
        s2 = db.insert("S", (1,))
        plan = EquiJoin(Base("R"), Base("S"), ["a"])
        res = plan.run(db)[(1,)]

        # 4 条派生：{r1,s1} {r1,s2} {r2,s1} {r2,s2}，彼此不可比较，
        # 因此全部是极小 witness。
        self.assertEqual(res.multiplicity, 4)
        self.assertEqual(len(res.minimal_witnesses), 4)

        # 自连接场景才会出现真正的包含：E 上 E 连接已在别处覆盖，
        # 这里用投影构造单表内的包含 witness。
        db2 = Database({"E": ["k", "v"]})
        e1 = db2.insert("E", (7, 1))
        e2 = db2.insert("E", (7, 2))
        plan2 = Project(Base("E"), ["k"])
        res2 = plan2.run(db2)[(7,)]
        self.assertEqual(res2.multiplicity, 2)
        # 两个单元素 witness，互不包含。
        self.assertEqual(
            set(res2.minimal_witnesses), {frozenset({e1}), frozenset({e2})}
        )

    def test_contained_witness_via_self_join_counts(self):
        # 自连接：{e1,e2} 被 {e1}、{e2} 包含，但仍出现在 witness_counts 中
        # 并贡献多重度；极小 witness 与最小删除集合只取极小者。
        db = Database({"E": ["k"]})
        e1 = db.insert("E", (7,))
        e2 = db.insert("E", (7,))
        e3 = db.insert("E", (8,))  # 不同键，不参与 (7,) 的派生
        plan = EquiJoin(Base("E"), Base("E"), ["k"])
        res = plan.run(db)[(7,)]

        self.assertEqual(res.multiplicity, 4)
        counts = res.witness_counts
        self.assertEqual(sum(counts.values()), 4)
        self.assertEqual(counts[frozenset({e1, e2})], 2)  # 被包含但贡献 2
        self.assertNotIn(frozenset({e1, e2}), res.minimal_witnesses)
        # e3 与任何删除集合都无关。
        for deletion in res.minimal_deletions:
            self.assertNotIn(e3, deletion)
        # 删除集合的击中性质：与每个极小 witness 都相交。
        for deletion in res.minimal_deletions:
            for witness in res.minimal_witnesses:
                self.assertTrue(deletion & witness)

    def test_hitting_set_generation_on_synthetic_families(self):
        # 直接对合成集合族验证极小击中集算法。
        family = {
            frozenset({1, 2}),
            frozenset({2, 3}),
            frozenset({3, 4}),
        }
        hs = set(minimal_hitting_sets(family))
        # 极小横贯：{2,3}、{1,3}、{2,4}
        self.assertEqual(
            hs,
            {
                frozenset({2, 3}),
                frozenset({1, 3}),
                frozenset({2, 4}),
            },
        )
        # 每个返回集合确实击中族中所有集合，且去掉任一元素后不再击中。
        for h in hs:
            for member in family:
                self.assertTrue(h & member)
            for element in h:
                smaller = h - frozenset({element})
                self.assertTrue(any(not (smaller & m) for m in family))

    def test_hitting_set_edge_cases(self):
        # 空族：空删除即可。
        self.assertEqual(minimal_hitting_sets([]), (frozenset(),))
        # 含空集：无法击中。
        self.assertEqual(
            minimal_hitting_sets([frozenset({1}), frozenset()]), ()
        )
        # 单集合族：每个元素各是一个极小横贯。
        self.assertEqual(
            set(minimal_hitting_sets([frozenset({1, 2, 3})])),
            {frozenset({1}), frozenset({2}), frozenset({3})},
        )


if __name__ == "__main__":
    unittest.main()
