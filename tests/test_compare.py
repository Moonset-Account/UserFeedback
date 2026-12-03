"""Version comparison: transition counts, minimal witnesses, ordering and
report ergonomics."""

import json
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


def boundary_pair():
    """age [0,10] + tier {a,b} (no missing): boundary moves 5 -> 6."""
    attrs = [
        fc.AttributeSpec("age", "int", min_value=0, max_value=10,
                         missing_allowed=False),
        fc.AttributeSpec("tier", "enum", values=("a", "b"),
                         missing_allowed=False),
    ]

    def version(name, cutoff):
        svc = fc.FlagSpec("svc", [
            fc.Rule(fc.attr_between("age", 0, cutoff), "child", name="child"),
            fc.Rule(fc.c_true(), "adult", name="adult"),
        ])
        return fc.Version(name, attrs, [svc], target="svc")

    return version("old", 5), version("new", 6), attrs


class TestCompareMatrixAndWitness(unittest.TestCase):
    def test_hand_computed_matrix_and_minimal_witness(self):
        old, new, _ = boundary_pair()
        report = fc.compare_versions(old, new)

        self.assertEqual(report.total_contexts, 11 * 2)
        self.assertEqual(sum(report.matrix.values()), 22)
        m = report.label_matrix
        # age [0,5] x 2 tiers stay child; age 6 x 2 move adult->child;
        # age [7,10] x 2 stay adult.
        self.assertEqual(m[("child", "child")], 6 * 2)
        self.assertEqual(m[("adult", "child")], 1 * 2)
        self.assertEqual(m[("adult", "adult")], 4 * 2)
        self.assertEqual(report.changed_context_count, 2)

        bucket = next(b for b in report.buckets if b.key == ("adult", "child"))
        self.assertEqual(bucket.representative, {"age": 6, "tier": "a"})
        self.assertIn("age=6", bucket.representative_region)
        self.assertEqual(report.witness, {"age": 6, "tier": "a"})
        self.assertEqual(
            (report.witness_transition[0].label, report.witness_transition[1].label),
            ("adult", "child"),
        )
        # Per-bucket representative map is exposed.
        self.assertEqual(
            report.representatives[("child", "child")], {"age": 0, "tier": "a"}
        )

    def test_identical_versions_have_no_witness(self):
        old, new, _ = boundary_pair()
        report = fc.compare_versions(old, old)
        self.assertEqual(
            set(report.label_matrix), {("child", "child"), ("adult", "adult")}
        )
        self.assertEqual(report.label_matrix[("child", "child")], 12)
        self.assertEqual(report.label_matrix[("adult", "adult")], 10)
        self.assertEqual(report.changed_buckets, [])
        self.assertIsNone(report.witness)
        self.assertFalse(report.has_new_reachable_cycle)

    def test_rule_reorder_with_disjoint_conditions_is_functionally_equal(self):
        attrs = [fc.AttributeSpec("age", "int", min_value=0, max_value=20,
                                  missing_allowed=False)]

        def make(order):
            low = fc.Rule(fc.attr_between("age", 0, 5), "low", name="low")
            high = fc.Rule(fc.attr_between("age", 6, 10), "high", name="high")
            rest = fc.Rule(fc.c_true(), "mid", name="mid")
            rules = [low, high, rest] if order == "forward" else [high, low, rest]
            flag = fc.FlagSpec("svc", rules)
            return fc.Version(order, attrs, [flag], target="svc")

        old, new = make("forward"), make("reversed")
        report = fc.compare_versions(old, new)
        self.assertEqual(report.changed_context_count, 0)
        self.assertEqual(report.label_matrix[("low", "low")], 6)   # ages 0..5
        self.assertEqual(report.label_matrix[("high", "high")], 5)  # ages 6..10
        self.assertEqual(report.label_matrix[("mid", "mid")], 10)  # ages 11..20
        # But the explanation interface observes the different walk order.
        self.assertEqual(
            fc.explain(old, "svc", {"age": 3}).matched_rule_index, 0
        )
        self.assertEqual(
            fc.explain(new, "svc", {"age": 3}).matched_rule_index, 1
        )

    def test_missing_values_interleaved_across_two_attributes(self):
        """age int[0,2]+missing (4) x region enum{cn,us}+missing (3) = 12."""
        attrs = [
            fc.AttributeSpec("age", "int", min_value=0, max_value=2,
                             missing_allowed=True),
            fc.AttributeSpec("region", "enum", values=("cn", "us"),
                             missing_allowed=True),
        ]
        old_flag = fc.FlagSpec("svc", [
            fc.Rule(fc.attr_is_missing("region"), "old-missing-region",
                    name="r-missing-region"),
            fc.Rule(fc.attr_eq("region", "cn"), "cn", name="r-cn"),
        ], default="rest")
        new_flag = fc.FlagSpec("svc", [
            fc.Rule(fc.attr_is_missing("age"), "new-missing-age",
                    name="n-missing-age"),
            fc.Rule(fc.attr_is_missing("region"), "new-missing-region",
                    name="n-missing-region"),
            fc.Rule(fc.attr_eq("region", "cn"), "cn", name="n-cn"),
        ], default="rest")
        old = fc.Version("old", attrs, [old_flag], target="svc")
        new = fc.Version("new", attrs, [new_flag], target="svc")

        report = fc.compare_versions(old, new)
        self.assertEqual(report.total_contexts, 12)
        m = report.label_matrix
        self.assertEqual(m[("old-missing-region", "new-missing-age")], 1)
        self.assertEqual(m[("old-missing-region", "new-missing-region")], 3)
        self.assertEqual(m[("cn", "new-missing-age")], 1)
        self.assertEqual(m[("cn", "cn")], 3)
        self.assertEqual(m[("rest", "new-missing-age")], 1)
        self.assertEqual(m[("rest", "rest")], 3)
        # Six contexts change value: the 3 age-missing contexts gain the new
        # top-priority rule, and the 3 age-present/region-missing contexts get
        # the renamed region-missing variant (rule reordering).
        self.assertEqual(report.changed_context_count, 6)
        # Lexicographic order puts missing age + missing region first.
        self.assertEqual(report.witness, {"age": None, "region": None})
        self.assertEqual(
            report.witness_transition[0].label, "old-missing-region"
        )
        self.assertEqual(
            report.witness_transition[1].label, "new-missing-age"
        )
        # The per-bucket minimal reps all use the missing age coordinate.
        self.assertEqual(
            report.representatives[("cn", "new-missing-age")],
            {"age": None, "region": "cn"},
        )
        self.assertEqual(
            report.representatives[("rest", "new-missing-age")],
            {"age": None, "region": "us"},
        )

    def test_target_defaults_and_explicit_override(self):
        old, new, _ = boundary_pair()  # both have target="svc"
        report = fc.compare_versions(old, new)
        self.assertEqual(report.target, "svc")

        no_target_old = fc.Version("o", old.attributes, old.flags)
        no_target_new = fc.Version("n", new.attributes, new.flags)
        with self.assertRaises(fc.ConfigError):
            fc.compare_versions(no_target_old, no_target_new)
        report2 = fc.compare_versions(no_target_old, no_target_new, target="svc")
        self.assertEqual(report2.changed_context_count, 2)

    def test_facade_compare_and_render(self):
        old, new, _ = boundary_pair()
        compiler = fc.FlagCompiler(old)
        report = compiler.compare(new)
        text = report.render_text()
        self.assertIn("版本对比 'old' -> 'new'", text)
        self.assertIn("按旧值/新值划分的上下文数", text)
        self.assertIn("adult -> child", text)
        self.assertIn("最小变化代表输入", text)
        self.assertIn("新增可达引用环: 否", text)
        # Structured report is JSON-safe and round-trips.
        data = report.to_dict()
        encoded = json.dumps(data, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["total_contexts"], 22)
        self.assertTrue(any(row["old"]["label"] == "adult" for row in decoded["matrix"]))

    def test_count_for_lookup(self):
        old, new, _ = boundary_pair()
        report = fc.compare_versions(old, new)
        self.assertEqual(report.count_for("adult", "child"), 2)
        self.assertEqual(report.count_for("nope", "nope"), 0)

    def test_incompatible_schemas_rejected(self):
        attrs_a = [fc.AttributeSpec("age", "int", min_value=0, max_value=10)]
        attrs_b = [fc.AttributeSpec("age", "int", min_value=0, max_value=20)]
        f = fc.FlagSpec("svc", [fc.Rule(fc.c_true(), "v")])
        old = fc.Version("old", attrs_a, [f], target="svc")
        new = fc.Version("new", attrs_b, [f], target="svc")
        with self.assertRaises(fc.ConfigError):
            fc.compare_versions(old, new)

    def test_no_match_is_a_report_outcome_category(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=3,
                                  missing_allowed=False)]
        # Old: no rule ever matches and no default -> NoMatchingRule everywhere.
        old = fc.Version("old", attrs, [fc.FlagSpec("svc", [
            fc.Rule(fc.c_false(), "never"),
        ])], target="svc")
        # New: adds a catch-all default.
        new = fc.Version("new", attrs, [fc.FlagSpec("svc", [
            fc.Rule(fc.c_false(), "never"),
        ], default="ok")], target="svc")

        same = fc.compare_versions(old, old)
        self.assertEqual(same.label_matrix, {("no_match", "no_match"): 4})
        self.assertIsNone(same.witness)
        import json
        json.dumps(same.to_dict())  # no_match outcome serializes

        report = fc.compare_versions(old, new)
        self.assertEqual(report.label_matrix, {("no_match", "ok"): 4})
        self.assertEqual(report.changed_context_count, 4)
        self.assertEqual(report.witness, {"x": 0})
        self.assertEqual(report.witness_transition[0].kind, "no_match")
        self.assertEqual(report.witness_transition[1].label, "ok")
        # Direct evaluation still raises the typed error for API callers.
        with self.assertRaises(fc.NoMatchingRuleError):
            fc.evaluate(old, "svc", {"x": 2})


if __name__ == "__main__":
    unittest.main(verbosity=2)
