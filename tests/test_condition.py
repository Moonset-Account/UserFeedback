"""嵌套审批条件的解析、求值、别名与边界测试。"""

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.condition import (
    AllOf,
    AnyOf,
    Party,
    Threshold,
    condition_party_names,
    condition_to_dict,
    describe_condition,
    evaluate_condition,
    parse_condition,
)


class TestParseAndEvaluate(unittest.TestCase):
    def test_bare_string_is_party_leaf(self):
        cond = parse_condition("alice")
        self.assertIsInstance(cond, Party)
        self.assertEqual(cond.name, "alice")
        self.assertTrue(evaluate_condition(cond, {"alice"}))
        self.assertFalse(evaluate_condition(cond, {"bob"}))

    def test_party_dict_form(self):
        cond = parse_condition({"op": "party", "party": " 甲 "})
        self.assertEqual(cond.name, "甲")  # 名称做 strip
        self.assertTrue(evaluate_condition(cond, {"甲"}))

    def test_any_all_nested_truth_table(self):
        # 任一(全部(甲,乙), 丙)
        cond = parse_condition({
            "op": "any",
            "children": [
                {"op": "all", "children": ["甲", "乙"]},
                "丙",
            ],
        })
        cases = [
            (set(), False),
            ({"甲"}, False),
            ({"甲", "乙"}, True),
            ({"丙"}, True),
            ({"甲", "丙"}, True),
            ({"甲", "乙", "丙"}, True),
            ({"乙", "丙"}, True),
        ]
        for present, expected in cases:
            self.assertIs(evaluate_condition(cond, present), expected, present)

    def test_threshold_party_count(self):
        cond = parse_condition({"op": "threshold", "k": 2,
                                "children": ["甲", "乙", "丙"]})
        for present, expected in [
            (set(), False),
            ({"甲"}, False),
            ({"甲", "乙"}, True),
            ({"甲", "丙"}, True),
            ({"乙", "丙"}, True),
            ({"甲", "乙", "丙"}, True),
        ]:
            self.assertIs(evaluate_condition(cond, present), expected, present)

    def test_threshold_parties_shortcut_and_chinese_aliases(self):
        cond = parse_condition({"至少": 2, "parties": ["甲", "乙", "丙"]})
        self.assertIsInstance(cond, Threshold)
        self.assertEqual(cond.k, 2)
        self.assertTrue(evaluate_condition(cond, {"甲", "乙"}))
        # 中文操作名的嵌套
        cond2 = parse_condition({"任一": [{"全部": ["甲", "乙"]}, "丙"]})
        self.assertIsInstance(cond2, AnyOf)
        self.assertTrue(evaluate_condition(cond2, {"甲", "乙"}))
        self.assertTrue(evaluate_condition(cond2, {"丙"}))
        self.assertFalse(evaluate_condition(cond2, {"甲"}))

    def test_shortcut_dict_keys(self):
        cond = parse_condition({"any": ["a", {"all": ["b", "c"]}]})
        self.assertIsInstance(cond, AnyOf)
        self.assertTrue(evaluate_condition(cond, {"b", "c"}))
        self.assertTrue(evaluate_condition(cond, {"a"}))
        self.assertFalse(evaluate_condition(cond, {"b"}))

    def test_bare_list_is_all(self):
        cond = parse_condition(["a", "b"])
        self.assertIsInstance(cond, AllOf)
        self.assertTrue(evaluate_condition(cond, {"a", "b"}))
        self.assertFalse(evaluate_condition(cond, {"a"}))

    def test_threshold_boundary_k_zero_and_too_large(self):
        k0 = parse_condition({"op": "threshold", "k": 0, "children": ["a", "b"]})
        self.assertTrue(evaluate_condition(k0, set()))  # 0 方到场也满足
        k0_empty = parse_condition({"op": "threshold", "k": 0, "children": []})
        self.assertTrue(evaluate_condition(k0_empty, set()))
        too_many = parse_condition({"op": "threshold", "k": 5,
                                    "children": ["a", "b"]})
        self.assertFalse(evaluate_condition(too_many, {"a", "b"}))

    def test_threshold_counts_nested_children(self):
        # k=2 计数的是“成立的子条件数”
        cond = Threshold(k=2, children=(
            AllOf(children=(Party("a"), Party("b"))),
            Party("c"),
            Party("d"),
        ))
        self.assertFalse(evaluate_condition(cond, {"a", "b"}))  # 仅第1个子条件成立
        self.assertTrue(evaluate_condition(cond, {"a", "b", "c"}))  # 前两个成立

    def test_party_names_ordered_unique(self):
        cond = parse_condition({
            "op": "any",
            "children": ["甲", {"op": "all", "children": ["乙", "甲"]}, "丙"],
        })
        self.assertEqual(condition_party_names(cond), ("甲", "乙", "丙"))

    def test_dict_roundtrip_and_description(self):
        spec = {"op": "threshold", "k": 2,
                "children": [{"op": "any", "children": ["甲", "乙"]}, "丙"]}
        cond = parse_condition(spec)
        again = parse_condition(condition_to_dict(cond))
        self.assertEqual(condition_to_dict(again), condition_to_dict(cond))
        text = describe_condition(cond)
        self.assertIn("至少2方", text)
        self.assertIn("任一(甲、乙)", text)

    def test_invalid_conditions_raise(self):
        with self.assertRaises(ValueError):
            parse_condition({"op": "unknown_op", "children": []})
        with self.assertRaises(ValueError):
            parse_condition({"op": "threshold", "children": ["a"]})  # 缺 k
        with self.assertRaises(ValueError):
            parse_condition({"op": "threshold", "k": -1, "children": ["a"]})
        with self.assertRaises(ValueError):
            parse_condition({"op": "threshold", "k": "2", "children": ["a"]})
        with self.assertRaises(ValueError):
            parse_condition(123)
        with self.assertRaises(ValueError):
            parse_condition({"op": "any", "children": "not-a-list"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
