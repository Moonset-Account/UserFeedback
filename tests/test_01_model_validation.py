"""模型层与输入规格校验测试。"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cardjoin import (  # noqa: E402
    Column,
    JoinRequest,
    JoinSpec,
    Marginal,
    Predicate,
    SpecError,
    TableStats,
    analyze_join,
    build_null_demo_request,
)
import fixtures  # noqa: E402


class TestModelCoercion(unittest.TestCase):
    def test_sequences_are_coerced_to_tuples(self):
        col = Column("a", ["x", "y"])
        self.assertIsInstance(col.values, tuple)
        m = Marginal(["a", "b"], ["x", 1], 2)
        self.assertIsInstance(m.columns, tuple)
        self.assertIsInstance(m.key, tuple)

    def test_marginal_count_must_be_non_negative_int(self):
        with self.assertRaises(SpecError):
            Marginal(("a",), ("x",), -1)
        with self.assertRaises(SpecError):
            Marginal(("a",), ("x",), 1.5)
        with self.assertRaises(SpecError):
            Marginal(("a",), ("x",), True)  # bool 不得冒充行数

    def test_marginal_arity_rules(self):
        with self.assertRaises(SpecError):
            Marginal(("a", "a"), ("x", "y"), 1)  # 双列必须不同
        with self.assertRaises(SpecError):
            Marginal(("a", "b", "c"), ("x", "y", "z"), 1)  # 只支持单/双列
        with self.assertRaises(SpecError):
            Marginal(("a", "b"), ("x",), 1)  # 键长度不匹配

    def test_join_spec_null_equal_normalization(self):
        spec = JoinSpec(("a", "b", "c"), ("a", "b", "c"))
        self.assertEqual(spec.null_equal, (False, False, False))
        spec2 = JoinSpec(("a", "b"), ("x", "y"), (True, False))
        self.assertEqual(spec2.null_equal, (True, False))
        with self.assertRaises(SpecError):
            JoinSpec(("a", "b"), ("a",), (False,))
        with self.assertRaises(SpecError):
            JoinSpec(("a", "b"), ("a", "b"), (True,))


class TestDictRoundTrip(unittest.TestCase):
    def test_request_dict_roundtrip_matches_object_api(self):
        req = fixtures.exact_three_col_request()
        payload = req.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        restored = JoinRequest.from_dict(json.loads(text))
        result_obj = analyze_join(req)
        result_dict = analyze_join(json.loads(text))
        result_restored = analyze_join(restored)
        self.assertEqual(result_dict.min_rows, result_obj.min_rows)
        self.assertEqual(result_dict.max_rows, result_obj.max_rows)
        self.assertEqual(result_restored.min_rows, 1)
        self.assertEqual(result_restored.max_rows, 1)

    def test_json_result_is_serializable(self):
        result = analyze_join(fixtures.ambiguous_mirror_request())
        encoded = result.json()
        decoded = json.loads(encoded)
        self.assertEqual(decoded["min_rows"], 0)
        self.assertEqual(decoded["max_rows"], 16)
        self.assertIn("minimum", decoded)
        self.assertIn("maximum", decoded)
        # NULL 键在 JSON 中应保持为 null，且 NULL 演示结果可序列化
        null_result = analyze_join(build_null_demo_request((True, True, True)))
        null_decoded = json.loads(null_result.json())
        self.assertEqual(null_decoded["min_rows"], 2)
        null_keys = [g["key"] for g in null_decoded["maximum"]["join_groups"]]
        self.assertTrue(any(None in key for key in null_keys))


class TestSpecValidation(unittest.TestCase):
    def _base_table(self, **overrides):
        params = dict(
            name="t",
            total_rows=2,
            columns=(Column("a", ("x", "y")), Column("b", (1, 2))),
            allowed_rows=(("x", 1), ("y", 2)),
            marginals=(),
        )
        params.update(overrides)
        return TableStats(**params)

    def test_marginal_unknown_column_rejected(self):
        table = self._base_table(
            marginals=(Marginal(("ghost",), ("z",), 1),)
        )
        req = JoinRequest(
            table, self._base_table(name="r"), JoinSpec(("a",), ("a",))
        )
        with self.assertRaises(SpecError) as ctx:
            analyze_join(req)
        self.assertIn("ghost", str(ctx.exception))

    def test_marginal_key_outside_domain_rejected(self):
        table = self._base_table(
            marginals=(Marginal(("a",), ("zzz",), 1),)
        )
        req = JoinRequest(
            table, self._base_table(name="r"), JoinSpec(("a",), ("a",))
        )
        with self.assertRaises(SpecError):
            analyze_join(req)

    def test_allowed_row_wrong_arity_and_duplicate_and_bad_value(self):
        bad_arity = self._base_table(allowed_rows=(("x",),))
        with self.assertRaises(SpecError):
            analyze_join(JoinRequest(
                bad_arity, self._base_table(name="r"), JoinSpec(("a",), ("a",))
            ))

        dup = self._base_table(allowed_rows=(("x", 1), ("x", 1)))
        with self.assertRaises(SpecError):
            analyze_join(JoinRequest(
                dup, self._base_table(name="r"), JoinSpec(("a",), ("a",))
            ))

        bad_value = self._base_table(allowed_rows=(("x", 99), ("y", 2)))
        with self.assertRaises(SpecError):
            analyze_join(JoinRequest(
                bad_value, self._base_table(name="r"), JoinSpec(("a",), ("a",))
            ))

    def test_join_column_unknown_on_either_side(self):
        left = self._base_table()
        right = self._base_table(name="r")
        with self.assertRaises(SpecError):
            analyze_join(JoinRequest(
                left, right, JoinSpec(("nope",), ("a",))
            ))
        with self.assertRaises(SpecError):
            analyze_join(JoinRequest(
                left, right, JoinSpec(("a",), ("nope",))
            ))

    def test_bad_filter_column_and_member_value(self):
        table = self._base_table()
        req = JoinRequest(
            table, self._base_table(name="r"), JoinSpec(("a",), ("a",)),
            left_filters=(Predicate("ghost", "eq", "x"),),
        )
        with self.assertRaises(SpecError):
            analyze_join(req)

        bad_in = JoinRequest(
            table, self._base_table(name="r"), JoinSpec(("a",), ("a",)),
            left_filters=(Predicate("a", "in", "xy"),),  # 字符串不是合法序列
        )
        with self.assertRaises(SpecError):
            analyze_join(bad_in)

    def test_predicate_unknown_op_rejected_at_construction(self):
        with self.assertRaises(SpecError):
            Predicate("a", "regex", ".*")


class TestPredicateSemantics(unittest.TestCase):
    def test_null_and_ordering_safety(self):
        row = {"a": None, "b": 3}
        self.assertTrue(Predicate("a", "is_null").matches(row))
        self.assertFalse(Predicate("a", "is_not_null").matches(row))
        self.assertFalse(Predicate("a", "lt", 1).matches(row))  # None 不抛错
        self.assertTrue(Predicate("b", "gt", 1).matches(row))
        self.assertTrue(Predicate("a", "eq", None).matches(row))
        self.assertFalse(Predicate("a", "ne", None).matches(row))
        self.assertTrue(Predicate("b", "in", (1, 3)).matches(row))
        self.assertTrue(Predicate("b", "not_in", (1, 2)).matches(row))


if __name__ == "__main__":
    unittest.main(verbosity=2)
