"""Boundary values, missing values, first-match ordering and validation."""

import json
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


def make_interval_flag(lo: int = 18, hi: int = 65, domain=(0, 120), missing=True):
    attrs = [fc.AttributeSpec(
        "age", "int", min_value=domain[0], max_value=domain[1],
        missing_allowed=missing,
    )]
    flag = fc.FlagSpec("f", [
        fc.Rule(fc.attr_between("age", lo, hi), "adult", name="interval"),
    ], default="other")
    return fc.Version("v", attrs, [flag], target="f")


class TestIntegerClosedInterval(unittest.TestCase):
    def test_endpoints_are_inclusive(self):
        version = make_interval_flag(18, 65)
        compiler = fc.FlagCompiler(version)
        cases = {
            17: "other", 18: "adult", 19: "adult", 64: "adult",
            65: "adult", 66: "other", 0: "other", 120: "other",
        }
        for age, expected in cases.items():
            with self.subTest(age=age):
                self.assertEqual(compiler.evaluate("f", {"age": age}).variant, expected)

    def test_missing_never_matches_interval(self):
        version = make_interval_flag()
        trace = fc.FlagCompiler(version).evaluate("f", {"age": None})
        self.assertEqual(trace.variant, "other")
        # The interval predicate itself records the observed missing value.
        cond_trace = trace.rules[0].condition
        self.assertFalse(cond_trace.ok)
        self.assertIsNone(cond_trace.detail["actual"])

    def test_interval_entirely_outside_domain_is_always_false(self):
        version = make_interval_flag(1000, 2000, domain=(0, 10), missing=False)
        compiler = fc.FlagCompiler(version)
        for age in range(11):
            self.assertEqual(compiler.evaluate("f", {"age": age}).variant, "other")


class TestMissingValues(unittest.TestCase):
    def test_enum_missing_is_its_own_value(self):
        attrs = [fc.AttributeSpec(
            "region", "enum", values=("cn", "us"), missing_allowed=True
        )]
        flag = fc.FlagSpec("f", [
            fc.Rule(fc.attr_is_missing("region"), "unknown", name="missing"),
            fc.Rule(fc.attr_eq("region", "cn"), "cn", name="cn"),
        ], default="rest")
        version = fc.Version("v", attrs, [flag], target="f")
        c = fc.FlagCompiler(version)
        self.assertEqual(c.evaluate("f", {"region": None}).variant, "unknown")
        self.assertEqual(c.evaluate("f", {"region": "cn"}).variant, "cn")
        self.assertEqual(c.evaluate("f", {"region": "us"}).variant, "rest")

    def test_absent_key_filled_with_missing(self):
        attrs = [fc.AttributeSpec("region", "enum", values=("cn",), missing_allowed=True)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.attr_is_missing("region"), "missing")])
        version = fc.Version("v", attrs, [flag], target="f")
        self.assertEqual(fc.evaluate(version, "f", {}).variant, "missing")

    def test_missing_disallowed_rejects_none_and_absent(self):
        attrs = [fc.AttributeSpec("age", "int", min_value=0, max_value=9,
                                  missing_allowed=False)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.c_true(), "ok")])
        version = fc.Version("v", attrs, [flag], target="f")
        c = fc.FlagCompiler(version)
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {"age": None})
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {})
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {"age": 10})
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {"age": "3"})
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {"age": True})  # bool is not an int value
        with self.assertRaises(fc.ContextError):
            c.evaluate("f", {"age": 3, "extra": 1})


class TestFirstMatchOrder(unittest.TestCase):
    def _version(self, order):
        attrs = [fc.AttributeSpec("tier", "enum", values=("free", "pro", "ent"),
                                  missing_allowed=False)]
        rules = [
            fc.Rule(fc.attr_eq("tier", "pro"), "pro-result", name="pro-rule"),
            fc.Rule(fc.attr_in("tier", ["free", "ent"]), "fe-result", name="fe-rule"),
            fc.Rule(fc.c_true(), "catch-all", name="all"),
        ]
        if order == "reversed":
            rules = list(reversed(rules))
        flag = fc.FlagSpec("f", rules)
        return fc.Version("v", attrs, [flag], target="f")

    def test_first_matching_rule_decides(self):
        c = fc.FlagCompiler(self._version("normal"))
        self.assertEqual(c.evaluate("f", {"tier": "pro"}).variant, "pro-result")
        trace = c.evaluate("f", {"tier": "ent"})
        self.assertEqual(trace.variant, "fe-result")
        self.assertEqual(trace.matched_rule_index, 1)
        # Earlier rule was evaluated and recorded as not matched.
        self.assertFalse(trace.rules[0].matched)
        self.assertTrue(trace.rules[1].matched)
        self.assertEqual(c.evaluate("f", {"tier": "free"}).variant, "fe-result")

    def test_reorder_changes_decision_for_overlapping_rules(self):
        # Reversing puts the catch-all first, so every context gets catch-all.
        c = fc.FlagCompiler(self._version("reversed"))
        for tier in ("free", "pro", "ent"):
            self.assertEqual(c.evaluate("f", {"tier": tier}).variant, "catch-all")
        trace = c.explain("f", {"tier": "pro"})
        self.assertEqual(trace.matched_rule_index, 0)
        self.assertEqual(trace.matched_rule_name, "all")

    def test_default_used_only_when_nothing_matches(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=3,
                                  missing_allowed=False)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.c_false(), "never")], default="fallback")
        version = fc.Version("v", attrs, [flag], target="f")
        trace = fc.FlagCompiler(version).evaluate("f", {"x": 1})
        self.assertEqual(trace.variant, "fallback")
        self.assertTrue(trace.used_default)
        self.assertIsNone(trace.matched_rule_index)

    def test_no_match_without_default_raises(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=3,
                                  missing_allowed=False)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.c_false(), "never")])
        version = fc.Version("v", attrs, [flag], target="f")
        with self.assertRaises(fc.NoMatchingRuleError) as ctx:
            fc.evaluate(version, "f", {"x": 1})
        self.assertEqual(ctx.exception.flag_name, "f")
        self.assertEqual(ctx.exception.rule_count, 1)


class TestConfigurationValidation(unittest.TestCase):
    def test_unknown_target_rejected(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=1)]
        with self.assertRaises(fc.ConfigError):
            fc.Version("v", attrs, [fc.FlagSpec("g", [])], target="nope")

    def test_unknown_attribute_reference_rejected(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=1)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.attr_eq("nope", 1), "v")])
        with self.assertRaises(fc.ConfigError):
            fc.Version("v", attrs, [flag])

    def test_unknown_flag_reference_rejected(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=1)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.flag_eq("ghost", "a"), "v")])
        with self.assertRaises(fc.ConfigError):
            fc.Version("v", attrs, [flag])

    def test_enum_predicate_value_must_be_declared(self):
        attrs = [fc.AttributeSpec("t", "enum", values=("a", "b"))]
        flag = fc.FlagSpec("f", [fc.Rule(fc.attr_eq("t", "zzz"), "v")])
        with self.assertRaises(fc.ConfigError):
            fc.Version("v", attrs, [flag])

    def test_duplicate_names_rejected(self):
        attrs = [
            fc.AttributeSpec("x", "int", min_value=0, max_value=1),
            fc.AttributeSpec("x", "int", min_value=0, max_value=2),
        ]
        with self.assertRaises(fc.ConfigError):
            fc.Version("v", attrs, [fc.FlagSpec("f", [])])

    def test_cyclic_graph_is_allowed_at_config_level(self):
        # Cycles are lazy: construction/validation must not reject them.
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=10)]
        a = fc.FlagSpec("a", [fc.Rule(fc.flag_eq("b", "x"), "A")])
        b = fc.FlagSpec("b", [fc.Rule(fc.flag_eq("a", "A"), "B")])
        version = fc.Version("v", attrs, [a, b])
        self.assertEqual(version.flag_names(), ["a", "b"])


class TestDslAndShortCircuit(unittest.TestCase):
    def test_dict_dsl_version_end_to_end(self):
        data = {
            "name": "dsl",
            "target": "svc",
            "attributes": [
                {"name": "age", "kind": "int", "min": 0, "max": 120},
                {"name": "tier", "kind": "enum", "values": ["free", "pro"]},
            ],
            "flags": [
                {"name": "tier_flag", "default": "free", "rules": [
                    {"name": "pro", "when": {"op": "eq", "attr": "tier", "value": "pro"},
                     "variant": "pro"},
                ]},
                {"name": "svc", "rules": [
                    {"name": "premium", "variant": "premium", "when": {"all": [
                        {"op": "between", "attr": "age", "lo": 18, "hi": 65},
                        {"op": "eq", "flag": "tier_flag", "value": "pro"},
                    ]}},
                    {"when": {"op": "true"}, "variant": "standard"},
                ]},
            ],
        }
        version = fc.version_from_dict(data)
        self.assertEqual(
            fc.evaluate(version, "svc", {"age": 30, "tier": "pro"}).variant,
            "premium",
        )
        self.assertEqual(
            fc.evaluate(version, "svc", {"age": 10, "tier": "pro"}).variant,
            "standard",
        )
        # Round-trip dict is JSON serializable.
        again = fc.version_to_dict(version)
        json.dumps(again, ensure_ascii=False)

    def test_all_short_circuits_and_marks_skipped_children(self):
        attrs = [fc.AttributeSpec("age", "int", min_value=0, max_value=10)]
        # g exists but must NOT be evaluated when the first clause is false.
        g = fc.FlagSpec("g", [fc.Rule(fc.c_true(), "g")])
        svc = fc.FlagSpec("svc", [
            fc.Rule(fc.all_of(
                fc.attr_between("age", 18, 30),          # false for age=3
                fc.flag_eq("g", "g"),                     # would be evaluated only if...
            ), "hit"),
            fc.Rule(fc.c_true(), "miss"),
        ])
        version = fc.Version("v", attrs, [g, svc], target="svc")
        trace = fc.evaluate(version, "svc", {"age": 3})
        self.assertEqual(trace.variant, "miss")
        all_trace = trace.rules[0].condition
        self.assertEqual(all_trace.kind, "all")
        self.assertTrue(all_trace.children[0].ok is False)
        skipped = all_trace.children[1]
        self.assertFalse(skipped.evaluated)
        self.assertIsNone(skipped.reference)

    def test_any_short_circuits_on_first_true(self):
        attrs = [fc.AttributeSpec("tier", "enum", values=("a", "b"),
                                  missing_allowed=False)]
        g = fc.FlagSpec("g", [fc.Rule(fc.c_true(), "g")])
        svc = fc.FlagSpec("svc", [
            fc.Rule(fc.any_of(
                fc.attr_eq("tier", "a"),
                fc.flag_eq("g", "g"),
            ), "hit"),
        ], default="none")
        version = fc.Version("v", attrs, [g, svc], target="svc")
        trace = fc.evaluate(version, "svc", {"tier": "a"})
        self.assertEqual(trace.variant, "hit")
        any_trace = trace.rules[0].condition
        self.assertTrue(any_trace.children[0].ok)
        self.assertFalse(any_trace.children[1].evaluated)


if __name__ == "__main__":
    unittest.main(verbosity=2)
