"""The per-context explanation interface and trace data contract."""

import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


def demo_version():
    attrs = [
        fc.AttributeSpec("tenant", "enum",
                         values=("acme", "globex", "initech"),
                         missing_allowed=True),
        fc.AttributeSpec("employees", "int", min_value=1, max_value=5000,
                         missing_allowed=True),
    ]
    plan = fc.FlagSpec("plan", [
        fc.Rule(fc.attr_eq("tenant", "acme"), "enterprise", name="acme"),
        fc.Rule(fc.attr_between("employees", 500, 5000), "enterprise",
                name="big-org"),
        fc.Rule(fc.attr_between("employees", 50, 499), "business",
                name="mid-org"),
    ], default="starter")
    variant = fc.FlagSpec("ui_variant", [
        fc.Rule(fc.all_of(
            fc.flag_eq("plan", "enterprise"),
            fc.attr_not_missing("tenant"),
        ), "new-dashboard", name="enterprise-dashboard"),
        fc.Rule(fc.flag_eq("plan", "business"), "classic-dashboard",
                name="business-dashboard"),
        fc.Rule(fc.c_true(), "legacy", name="fallback"),
    ])
    return fc.Version("demo", attrs, [plan, variant], target="ui_variant")


class TestExplainApi(unittest.TestCase):
    def test_facade_and_function_entry_points_agree(self):
        version = demo_version()
        ctx = {"tenant": "acme", "employees": 12}
        via_facade = fc.FlagCompiler(version).explain("ui_variant", ctx)
        via_function = fc.explain(version, "ui_variant", ctx)
        self.assertEqual(via_facade.variant, via_function.variant)
        self.assertEqual(via_facade.variant, "new-dashboard")
        self.assertEqual(via_facade.matched_rule_index, 0)

    def test_trace_lists_every_walked_rule_with_verdict(self):
        version = demo_version()
        trace = fc.explain(version, "ui_variant",
                           {"tenant": "globex", "employees": 100})
        # plan: globex not acme; employees=100 -> business (rule index 2 of plan)
        # ui_variant rule0: plan==enterprise? plan=business -> false (walked);
        # rule1 matches -> walk stops; later rules are not walked.
        self.assertEqual(trace.variant, "classic-dashboard")
        self.assertEqual([r.index for r in trace.rules], [0, 1])
        self.assertFalse(trace.rules[0].matched)
        self.assertTrue(trace.rules[1].matched)
        self.assertEqual(trace.matched_rule_index, 1)
        # Rule 0's failed flag predicate carries the nested plan trace.
        rule0_all = trace.rules[0].condition
        flag_child = next(c for c in rule0_all.children if c.kind == "flag")
        self.assertEqual(flag_child.reference.variant, "business")
        self.assertEqual(flag_child.reference.matched_rule_index, 2)

    def test_rendered_explanation_is_informative(self):
        version = demo_version()
        text = fc.FlagCompiler(version).render_explanation(
            "ui_variant", {"tenant": None, "employees": 10})
        # tenant missing -> plan starter; ui_variant falls to legacy.
        self.assertIn("上下文: {tenant=<missing>, employees=10}", text)
        self.assertIn("=> 最终变体 'legacy'（命中规则 #2 'fallback'）", text)
        self.assertIn("规则 #0 'enterprise-dashboard': 未命中", text)
        # Rule 0 evaluates the plan reference first (and short-circuits the
        # later tenant clause), showing the observed final variant.
        self.assertIn(
            "flag 'plan' eq 'enterprise'  (actual variant='starter')", text)
        self.assertIn("[X]", text)
        self.assertIn("短路未求值", text)
        # Nested plan walk is rendered with its default fallback.
        self.assertIn("'plan' -> 'starter' (default)", text)

    def test_structured_trace_contract(self):
        version = demo_version()
        data = fc.explain(version, "ui_variant",
                          {"tenant": "initech", "employees": 700}).to_dict()
        self.assertEqual(data["flag"], "ui_variant")
        self.assertEqual(data["variant"], "new-dashboard")
        self.assertFalse(data["used_default"])
        self.assertEqual(data["context"]["tenant"], "initech")
        # JSON round trip.
        import json
        json.loads(json.dumps(data, ensure_ascii=False))

    def test_explain_unknown_flag_raises_config_error(self):
        version = demo_version()
        with self.assertRaises(fc.ConfigError):
            fc.explain(version, "ghost", {"tenant": "acme", "employees": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
