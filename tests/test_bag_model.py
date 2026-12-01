"""袋、差异排序、表规格校验、向量枚举次序与唯一约束的单元测试。"""

import unittest
from itertools import product

from bagquery import (
    Bag,
    QueryDomain,
    SpecError,
    TableSpec,
    row_sort_key,
)
from bagquery.model import DiffEntry


class TestBag(unittest.TestCase):
    def test_add_merge_and_counts(self):
        bag = Bag().add((1, "a"), 2).add((1, "a"), 3).add((2, None), 1)
        self.assertEqual(bag.count((1, "a")), 5)
        self.assertEqual(bag.count((2, None)), 1)
        self.assertEqual(bag.distinct_count(), 2)
        self.assertEqual(bag.total_count(), 6)

        other = Bag({(1, "a"): 1, (3, "z"): 4})
        merged = bag.merge(other)
        self.assertEqual(merged.count((1, "a")), 6)
        self.assertEqual(merged.count((2, None)), 1)
        self.assertEqual(merged.count((3, "z")), 4)
        # 原袋不被修改（共享实例安全性）
        self.assertEqual(bag.count((1, "a")), 5)

    def test_from_rows_counts_duplicates(self):
        bag = Bag.from_rows([(1,), (1,), (2,), (None,), (None,)])
        self.assertEqual(bag.as_dict(), {(1,): 2, (2,): 1, (None,): 2})

    def test_equality_ignores_insertion_order(self):
        self.assertEqual(Bag({"a": 1, "b": 2}), Bag({"b": 2, "a": 1}))
        self.assertNotEqual(Bag({"a": 1}), Bag({"a": 2}))

    def test_diff_entries_and_safe_order_with_null_and_mixed_types(self):
        left = Bag({(1, None): 3, (2, "a"): 1, (None, "x"): 1})
        right = Bag({(1, None): 1, (2, "a"): 1, (None, "x"): 2, (9, "z"): 4})
        diff = left.diff(right)
        rows = [entry.row for entry in diff]
        # 排序不应因 None 与 int 直接比较而抛 TypeError
        self.assertEqual(rows, sorted(rows, key=row_sort_key))
        by_row = {entry.row: entry for entry in diff}
        self.assertEqual(
            by_row[(1, None)], DiffEntry((1, None), 3, 1)
        )
        self.assertEqual(by_row[(1, None)].delta, 2)
        self.assertEqual(by_row[(None, "x")], DiffEntry((None, "x"), 1, 2))
        self.assertEqual(by_row[(None, "x")].delta, -1)
        self.assertEqual(by_row[(9, "z")], DiffEntry((9, "z"), 0, 4))
        # 重数相同的行不出现
        self.assertNotIn((2, "a"), by_row)

    def test_negative_or_zero_counts_rejected(self):
        with self.assertRaises(ValueError):
            Bag({(1,): -1})
        with self.assertRaises(ValueError):
            Bag().add((1,), 0)


class TestTableSpecValidation(unittest.TestCase):
    def _spec(self, **overrides):
        params = dict(
            name="T",
            columns=("a", "b"),
            candidates=((1, "x"),),
            caps=(1,),
        )
        params.update(overrides)
        return TableSpec(**params)

    def test_valid_minimal_spec(self):
        spec = self._spec(nullable=frozenset({"b"}))
        self.assertEqual(spec.column_index("b"), 1)

    def test_arity_mismatch_rejected(self):
        with self.assertRaises(SpecError):
            self._spec(candidates=((1, "x", 3),))
        with self.assertRaises(SpecError):
            self._spec(candidates=((1,),))

    def test_null_in_non_nullable_column_rejected(self):
        with self.assertRaises(SpecError):
            self._spec(candidates=((1, None),))
        # 声明可空后允许
        spec = self._spec(candidates=((1, None),), nullable=frozenset({"b"}))
        self.assertEqual(spec.candidates[0][1], None)

    def test_unknown_nullable_and_key_columns_rejected(self):
        with self.assertRaises(SpecError):
            self._spec(nullable=frozenset({"nope"}))
        with self.assertRaises(SpecError):
            self._spec(unique_keys=(("a", "nope"),))
        with self.assertRaises(SpecError):
            self._spec(unique_keys=((),))

    def test_duplicate_columns_and_bad_caps_rejected(self):
        with self.assertRaises(SpecError):
            self._spec(columns=("a", "a"))
        with self.assertRaises(SpecError):
            self._spec(caps=(0, 1))  # 长度与 1 个候选不一致
        with self.assertRaises(SpecError):
            self._spec(caps=(-1,))
        with self.assertRaises(SpecError):
            self._spec(caps=(True,))  # 布尔不是合法重数
        with self.assertRaises(SpecError):
            self._spec(caps=("2",))  # 重数必须是整数
        with self.assertRaises(SpecError):
            self._spec(caps=2)  # caps 必须是序列

    def test_scale_limits(self):
        with self.assertRaises(SpecError):
            TableSpec(
                name="T", columns=("a",),
                candidates=tuple((i,) for i in range(5)),
                caps=(1,) * 5,
            )
        tables = [
            TableSpec(name=f"T{i}", columns=("a",), candidates=((i,),), caps=(1,))
            for i in range(4)
        ]
        with self.assertRaises(SpecError):
            QueryDomain(tuple(tables))
        with self.assertRaises(SpecError):
            QueryDomain((self._spec(name="T"), self._spec(name="T")))

    def test_uniform_cap_helper(self):
        spec = TableSpec.uniform_cap(
            "T", ("a",), ((1,), (2,), (3,)), cap=2, unique_keys=(("a",),)
        )
        self.assertEqual(spec.caps, (2, 2, 2))
        self.assertEqual(spec.unique_keys, (("a",),))


class TestVectorEnumeration(unittest.TestCase):
    def test_order_matches_total_then_lex_for_random_caps(self):
        cap_vectors = [
            (0,),
            (2,),
            (1, 1),
            (2, 1),
            (1, 2),
            (2, 2, 1),
            (0, 2, 0, 1),
        ]
        for caps in cap_vectors:
            # 把整个 cap 序列放进同一张表的多个候选槽位（每表最多 4 候选，
            # 这里最长序列恰好 4），槽位展平顺序即 caps 顺序。
            domain = QueryDomain((
                TableSpec(
                    name="T",
                    columns=("v",),
                    candidates=tuple((i,) for i in range(len(caps))),
                    caps=caps,
                ),
            ))
            enumerated = list(domain.iter_vectors())
            expected = sorted(
                product(*[range(c + 1) for c in caps]),
                key=lambda v: (sum(v), v),
            )
            self.assertEqual(
                enumerated,
                expected,
                msg=f"caps={caps} 枚举次序不符合 (sum, lex)",
            )
            self.assertEqual(len(enumerated), domain.raw_vector_count())

    def test_order_specific_example(self):
        # 两个槽位 caps=(2,1)：与题面演示一致的次序
        domain = QueryDomain((
            TableSpec("L", ("v",), ((1,),), (2,)),
            TableSpec("R", ("w",), ((1,),), (1,)),
        ))
        self.assertEqual(
            list(domain.iter_vectors()),
            [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)],
        )

    def test_build_instance_expands_and_merges(self):
        domain = QueryDomain((
            TableSpec("T", ("a", "b"), ((1, "x"), (1, "x"), (2, "y")), (2, 1, 0)),
        ))
        # 两个相同候选槽位 (1,'x') 分别取 2 和 1 -> 袋中 (1,'x') 共 3 份
        instance = domain.build_instance((2, 1, 0))
        bag = instance["T"].bag
        self.assertEqual(bag.count((1, "x")), 3)
        self.assertEqual(bag.count((2, "y")), 0)
        self.assertEqual(bag.total_count(), 3)
        self.assertEqual(domain.vector_label((2, 1, 0)), "(" "T#0=2, T#1=1, T#2=0)")

    def test_build_instance_rejects_out_of_range(self):
        domain = QueryDomain((TableSpec("T", ("a",), ((1,),), (2,)),))
        with self.assertRaises(SpecError):
            domain.build_instance((3,))
        with self.assertRaises(SpecError):
            domain.build_instance((1, 1))


class TestUniqueConstraints(unittest.TestCase):
    def test_duplicate_same_candidate_with_non_null_key_violates(self):
        domain = QueryDomain((
            TableSpec(
                "T", ("k", "v"), ((1, "a"),), (2,),
                unique_keys=(("k",),),
            ),
        ))
        self.assertEqual(domain.constraint_problems_for_vector((1,)), ())
        problems = domain.constraint_problems_for_vector((2,))
        self.assertEqual(len(problems), 1)
        self.assertIn("唯一键", problems[0])

    def test_distinct_candidates_colliding_on_key_violate(self):
        domain = QueryDomain((
            TableSpec(
                "T", ("k", "v"), ((1, "a"), (1, "b")), (1, 1),
                unique_keys=(("k",),),
            ),
        ))
        self.assertEqual(domain.constraint_problems_for_vector((1, 0)), ())
        self.assertEqual(domain.constraint_problems_for_vector((0, 1)), ())
        problems = domain.constraint_problems_for_vector((1, 1))
        self.assertEqual(len(problems), 1)
        self.assertIn("[1]", problems[0])

    def test_null_key_allows_multiple_rows(self):
        domain = QueryDomain((
            TableSpec(
                "T", ("k", "u", "v"),
                ((1, None, "a"), (1, None, "b")),
                (2, 2),
                nullable=frozenset({"u"}),
                unique_keys=(("k", "u"),),
            ),
        ))
        # 两个候选的键都含 NULL，即使各自重复到上限、甚至同时取满，
        # 都不违反“允许多行含空键”的规则。
        self.assertEqual(domain.constraint_problems_for_vector((2, 2)), ())
        self.assertTrue(domain.is_valid_vector((2, 2)))

    def test_unique_key_on_nullable_single_column_still_allows_nulls(self):
        domain = QueryDomain((
            TableSpec(
                "T", ("k",), ((None,),), (3,),
                nullable=frozenset({"k"}),
                unique_keys=(("k",),),
            ),
        ))
        self.assertEqual(domain.constraint_problems_for_vector((3,)), ())


if __name__ == "__main__":
    unittest.main()
