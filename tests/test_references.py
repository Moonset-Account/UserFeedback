"""Cross-flag final-variant references: chains, operators and traces."""

import json
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


def chain_version():
    attrs = [
        fc.AttributeSpec("tier", "enum", values=("free", "pro", "ent"),
                         missing_allowed=False),
        fc.AttributeSpec("age", "int", min_value=0, max_value=100,
                         missing_allowed=False),
    ]
    base = fc.FlagSpec("base", [
        fc.Rule(fc.attr_eq("tier", "ent"), "base-ent", name="b-ent"),
        fc.Rule(fc.attr_eq("tier", "pro"), "base-pro", name="b-pro"),
    ], default="base-free")
    middle = fc.FlagSpec("middle", [
        fc.Rule(fc.flag_in("base", ["base-ent", "base-pro"]), "mid-paid",
                name="m-paid"),
        fc.Rule(fc.flag_eq("base", "base-free"), "mid-free", name="m-free"),
    ])
    top = fc.FlagSpec("top", [
        fc.Rule(fc.all_of(
            fc.attr_between("age", 18, 65),
            fc.flag_eq("middle", "mid-paid"),
        ), "top-premium", name="t-premium"),
        fc.Rule(fc.flag_ne("middle", "mid-paid"), "top-other", name="t-other"),
        fc.Rule(fc.c_true(), "top-fallback", name="t-fallback"),
    ])
    return fc.Version("chain", attrs, [base, middle, top], target="top")


class TestReferences(unittest.TestCase):
    def test_chain_resolves_to_final_variant(self):
        version = chain_version()
        c = fc.FlagCompiler(version)
        # Age inside [18,65] and middle paid -> rule 0 premium.
        self.assertEqual(c.evaluate("top", {"tier": "ent", "age": 30}).variant,
                         "top-premium")
        # Age outside the interval: rule 0's age clause fails first and the
        # middle reference is short-circuited; paid middle makes rule 1's ne
        # false, so the catch-all rule 2 decides.
        trace_paid_old = c.evaluate("top", {"tier": "pro", "age": 70})
        self.assertEqual(trace_paid_old.variant, "top-fallback")
        self.assertEqual(trace_paid_old.matched_rule_index, 2)
        rule0_all = trace_paid_old.rules[0].condition
        self.assertFalse(rule0_all.children[0].ok)  # age clause false
        self.assertFalse(rule0_all.children[1].evaluated)  # flag ref skipped
        # Free tier -> middle=mid-free -> rule 1 (ne paid) matches.
        self.assertEqual(c.evaluate("top", {"tier": "free", "age": 30}).variant,
                         "top-other")
        trace = c.evaluate("top", {"tier": "free", "age": 70})
        self.assertEqual(trace.variant, "top-other")
        self.assertEqual(trace.matched_rule_index, 1)

    def test_nested_trace_contains_referenced_flag_walk(self):
        version = chain_version()
        trace = fc.explain(version, "top", {"tier": "pro", "age": 25})
        self.assertEqual(trace.variant, "top-premium")
        # Rule 0's ALL condition has a flag predicate on 'middle'.
        all_cond = trace.rules[0].condition
        flag_nodes = [ch for ch in all_cond.children if ch.kind == "flag"]
        self.assertEqual(len(flag_nodes), 1)
        middle_trace = flag_nodes[0].reference
        self.assertIsNotNone(middle_trace)
        self.assertEqual(middle_trace.flag, "middle")
        self.assertEqual(middle_trace.variant, "mid-paid")
        # Middle's own trace references base.
        m_flag = [r for r in middle_trace.rules if r.condition.kind == "flag"][0]
        self.assertIsNotNone(m_flag.condition.reference)
        self.assertEqual(m_flag.condition.reference.flag, "base")
        self.assertEqual(m_flag.condition.reference.variant, "base-pro")

    def test_reference_result_used_in_disjunction(self):
        attrs = [fc.AttributeSpec("t", "enum", values=("a", "b"),
                                  missing_allowed=False)]
        g = fc.FlagSpec("g", [fc.Rule(fc.attr_eq("t", "a"), "g-a")], default="g-x")
        f = fc.FlagSpec("f", [
            fc.Rule(fc.any_of(
                fc.attr_eq("t", "b"),
                fc.flag_eq("g", "g-a"),
            ), "hit"),
        ], default="miss")
        version = fc.Version("v", attrs, [g, f], target="f")
        c = fc.FlagCompiler(version)
        self.assertEqual(c.evaluate("f", {"t": "a"}).variant, "hit")  # via g
        self.assertEqual(c.evaluate("f", {"t": "b"}).variant, "hit")  # via attr
        # t=b: attr clause short-circuits, g must not be evaluated.
        trace = c.evaluate("f", {"t": "b"})
        any_cond = trace.rules[0].condition
        self.assertFalse(any_cond.children[1].evaluated)

    def test_same_flag_referenced_from_multiple_rules(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=10,
                                  missing_allowed=False)]
        g = fc.FlagSpec("g", [fc.Rule(fc.attr_between("x", 0, 5), "low")],
                        default="high")
        f = fc.FlagSpec("f", [
            fc.Rule(fc.flag_eq("g", "low"), "r0"),
            fc.Rule(fc.flag_eq("g", "high"), "r1"),
        ])
        version = fc.Version("v", attrs, [g, f], target="f")
        c = fc.FlagCompiler(version)
        self.assertEqual(c.evaluate("f", {"x": 3}).variant, "r0")
        self.assertEqual(c.evaluate("f", {"x": 8}).variant, "r1")

    def test_trace_to_dict_is_json_serializable(self):
        version = chain_version()
        trace = fc.explain(version, "top", {"tier": "ent", "age": 30})
        data = trace.to_dict()
        text = json.dumps(data, ensure_ascii=False)
        self.assertIn("top-premium", text)
        self.assertEqual(data["flag"], "top")
        self.assertEqual(data["matched_rule_name"], "t-premium")

    def test_render_text_documents_the_walk(self):
        version = chain_version()
        text = fc.FlagCompiler(version).render_explanation(
            "top", {"tier": "ent", "age": 30}
        )
        self.assertIn("开关 'top'", text)
        self.assertIn("top-premium", text)
        self.assertIn("规则 #0 't-premium': 命中", text)
        self.assertIn("引用开关", text)
        self.assertIn("'base' -> 'base-ent'", text)
        self.assertIn("[OK]", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
