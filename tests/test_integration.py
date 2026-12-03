"""Integrated end-to-end scenario mirroring examples/quickstart.py.

Combines every required ingredient at once: finite enum + integer closed
interval + missing values on two attributes, a derived auxiliary flag,
cross-flag references inside ordered rules, a boundary move between versions,
and a newly added guarded self-cycle.  The symbolic report is checked against
exhaustive evaluation of all 80,004 concrete contexts.
"""

import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flagcompiler as fc  # noqa: E402
from _support import brute_label_matrix, brute_reachable_cycles  # noqa: E402


def build_version(name, cutoff, add_cycle):
    attributes = [
        fc.AttributeSpec("plan", "enum",
                         values=("free", "pro", "enterprise"),
                         missing_allowed=True),
        fc.AttributeSpec("seats", "int", min_value=1, max_value=20_000,
                         missing_allowed=True),
    ]
    plan_flag = fc.FlagSpec("plan_variant", [
        fc.Rule(fc.attr_eq("plan", "enterprise"), "enterprise"),
        fc.Rule(fc.attr_eq("plan", "pro"), "pro"),
        fc.Rule(fc.attr_between("seats", 1000, 20_000), "enterprise"),
        fc.Rule(fc.attr_between("seats", 50, 999), "pro"),
    ], default="free")
    rules = [
        fc.Rule(fc.all_of(
            fc.attr_between("seats", 1, cutoff),
            fc.flag_in("plan_variant", ["pro", "enterprise"]),
        ), "new-dashboard"),
        fc.Rule(fc.flag_eq("plan_variant", "enterprise"), "enterprise-dashboard"),
        fc.Rule(fc.c_true(), "legacy-dashboard"),
    ]
    if add_cycle:
        rules.insert(0, fc.Rule(fc.all_of(
            fc.attr_between("seats", 1, 3),
            fc.flag_eq("dashboard", "new-dashboard"),
        ), "cycled-dashboard"))
    return fc.Version(name, attributes, [plan_flag,
                                        fc.FlagSpec("dashboard", rules)],
                      target="dashboard")


class TestIntegratedScenario(unittest.TestCase):
    def setUp(self):
        self.old = build_version("old", 200, False)
        self.new = build_version("new", 500, True)

    def test_universe_size(self):
        self.assertEqual(
            fc.partition.total_domain_size(self.old), 4 * 20_001,
        )

    def test_symbolic_matrix_matches_exhaustive_oracle(self):
        report = fc.compare_versions(self.old, self.new)
        brute = brute_label_matrix(self.old, self.new, "dashboard")
        self.assertEqual(report.label_matrix, dict(brute))
        self.assertEqual(sum(report.label_matrix.values()), 80_004)
        # Expected aggregate signals from the hand-analysed scenario.
        m = report.label_matrix
        self.assertEqual(m[("legacy-dashboard", "new-dashboard")], 900)
        self.assertEqual(m[("enterprise-dashboard", "new-dashboard")], 300)
        self.assertEqual(m[("legacy-dashboard", "cycle:dashboard")], 6)
        self.assertEqual(m[("new-dashboard", "cycle:dashboard")], 6)
        self.assertTrue(report.has_new_reachable_cycle)
        self.assertEqual([c.cycle for c in report.added_cycles], [("dashboard",)])

    def test_cycle_counts_match_exhaustive_oracle(self):
        report = fc.compare_versions(self.old, self.new)
        self.assertEqual(
            {k: f.affected_context_count for k, f in report.new_cycles.items()},
            brute_reachable_cycles(self.new),
        )
        self.assertEqual(report.old_cycles, {})
        # The cycle region is seats 1..3 (3 values) x 4 plan values = 12.
        self.assertEqual(report.new_cycles[("dashboard",)].affected_context_count, 12)
        witness = report.added_cycles[0].witnesses[0]
        self.assertEqual(witness, {"plan": None, "seats": 1})

    def test_explanation_on_demo_context(self):
        trace = fc.FlagCompiler(self.new).explain(
            "dashboard", {"plan": "pro", "seats": 120})
        self.assertEqual(trace.variant, "new-dashboard")
        self.assertEqual(trace.matched_rule_index, 1)  # cycle guard skipped/false

    def test_demo_script_runs_clean(self):
        # The shipped example must remain executable end-to-end.
        import subprocess
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, str(root / "examples" / "quickstart.py")],
            capture_output=True, text=True, cwd=str(root), timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("新增可达引用环: 是", proc.stdout)
        self.assertIn("80,004", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
