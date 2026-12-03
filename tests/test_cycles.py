"""Lazy reference cycles: only contexts that actually walk into a ring error.

Covers direct self-cycles, two-flag cycles guarded by attribute regions,
symbolic reachable-cycle discovery with witnesses/counts, brute-force
cross-check, and the "newly added reachable cycle" comparison output.
"""

import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flagcompiler as fc  # noqa: E402
from _support import brute_reachable_cycles  # noqa: E402


def guarded_two_flag_versions(guard_lo: int, guard_hi: int):
    """Old/new pair sharing a cyclic A<->B graph.

    The A->B reference sits behind ``x in [guard_lo, guard_hi]``; B always
    references A.  With an out-of-domain guard the ring is static but never
    reached; with an in-domain guard it is reachable on the guard region.
    """
    attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=10,
                              missing_allowed=False)]
    a = fc.FlagSpec("a", [
        fc.Rule(fc.all_of(
            fc.attr_between("x", guard_lo, guard_hi),
            fc.flag_eq("b", "b-result"),
        ), "a-cycled", name="a-guarded"),
        fc.Rule(fc.c_true(), "a-ok", name="a-fallback"),
    ])
    b = fc.FlagSpec("b", [
        fc.Rule(fc.flag_eq("a", "a-cycled"), "b-cycled", name="b-ref-a"),
    ], default="b-result")
    return fc.Version("guarded", attrs, [a, b], target="a")


def self_cycle_version():
    attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=10,
                              missing_allowed=False)]
    f = fc.FlagSpec("f", [
        fc.Rule(fc.all_of(
            fc.attr_between("x", 0, 5),
            fc.flag_eq("f", "loop"),
        ), "loop-result", name="self-loop"),
        fc.Rule(fc.c_true(), "safe", name="fallback"),
    ])
    return fc.Version("self", attrs, [f], target="f")


class TestLazyCycleEvaluation(unittest.TestCase):
    def test_direct_self_cycle_triggered_inside_guard_region(self):
        version = self_cycle_version()
        c = fc.FlagCompiler(version)
        for x in (0, 3, 5):  # closed interval endpoints included
            with self.subTest(x=x):
                with self.assertRaises(fc.ReferenceCycleError) as cm:
                    c.evaluate("f", {"x": x})
                self.assertEqual(cm.exception.cycle_path, ("f", "f"))
                self.assertEqual(cm.exception.cycle, ("f",))
                self.assertEqual(cm.exception.context, {"x": x})

    def test_self_cycle_not_walked_outside_guard_due_to_short_circuit(self):
        version = self_cycle_version()
        c = fc.FlagCompiler(version)
        for x in (6, 7, 10):
            with self.subTest(x=x):
                trace = c.evaluate("f", {"x": x})
                self.assertEqual(trace.variant, "safe")
                self.assertEqual(trace.matched_rule_index, 1)

    def test_two_flag_cycle_path(self):
        version = guarded_two_flag_versions(0, 4)
        c = fc.FlagCompiler(version)
        with self.assertRaises(fc.ReferenceCycleError) as cm:
            c.evaluate("a", {"x": 2})
        # a -> b -> a, with the closing re-entry repeated.
        self.assertEqual(cm.exception.cycle_path, ("a", "b", "a"))
        self.assertEqual(fc.canonical_cycle(cm.exception.cycle_path), ("a", "b"))

    def test_cycle_depends_on_context_region(self):
        version = guarded_two_flag_versions(0, 4)
        c = fc.FlagCompiler(version)
        with self.assertRaises(fc.ReferenceCycleError):
            c.evaluate("a", {"x": 4})   # boundary inside
        trace = c.evaluate("a", {"x": 5})  # just outside -> guarded clause false
        self.assertEqual(trace.variant, "a-ok")
        # Evaluating b alone outside the region terminates via a's fallback.
        b_trace = c.evaluate("b", {"x": 8})
        self.assertEqual(b_trace.variant, "b-result")

    def test_explain_on_cycle_raises_the_typed_error(self):
        version = self_cycle_version()
        with self.assertRaises(fc.ReferenceCycleError):
            fc.explain(version, "f", {"x": 1})


class TestReachableCycleScan(unittest.TestCase):
    def test_unreachable_static_cycle_is_not_reported(self):
        version = guarded_two_flag_versions(100, 200)  # outside [0,10] domain
        # The graph still contains edges a->b and b->a ...
        refs = [n for f in version.flags for r in f.rules
                for n in fc.conditions.walk_conditions(r.when)
                if isinstance(n, fc.FlagCond)]
        self.assertTrue(any(n.flag == "b" for n in refs))
        self.assertTrue(any(n.flag == "a" for n in refs))
        findings = fc.find_reachable_cycles(version)
        self.assertEqual(findings, {})

    def test_reachable_cycle_finding_has_witness_region_and_count(self):
        version = guarded_two_flag_versions(0, 4)
        findings = fc.find_reachable_cycles(version)
        key = ("a", "b")
        self.assertIn(key, findings)
        finding = findings[key]
        # Region x in [0,4] has 5 concrete contexts; the missing atom is off.
        self.assertEqual(finding.affected_context_count, 5)
        self.assertEqual(len(finding.occurrences), 1)
        occ = finding.occurrences[0]
        self.assertEqual(occ.witness, {"x": 0})  # minimal rep of [0,4]
        self.assertIn("x∈[0,4]", occ.region)
        self.assertEqual(occ.weight, 5)
        self.assertEqual(occ.path, ("a", "b", "a"))

    def test_scan_matches_exhaustive_brute_force(self):
        for lo, hi in ((0, 4), (3, 7), (100, 200)):
            version = guarded_two_flag_versions(lo, hi)
            with self.subTest(guard=(lo, hi)):
                symbolic = {
                    key: finding.affected_context_count
                    for key, finding in fc.find_reachable_cycles(version).items()
                }
                brute = brute_reachable_cycles(version)
                self.assertEqual(symbolic, brute)

    def test_self_cycle_scan_count(self):
        version = self_cycle_version()
        findings = fc.find_reachable_cycles(version)
        self.assertIn(("f",), findings)
        # x in [0,5] inclusive -> 6 contexts.
        self.assertEqual(findings[("f",)].affected_context_count, 6)
        brute = brute_reachable_cycles(version)
        self.assertEqual(brute, {("f",): 6})


class TestCycleDiffBetweenVersions(unittest.TestCase):
    def test_newly_reachable_cycle_is_reported(self):
        old = guarded_two_flag_versions(100, 200)  # ring exists but unreachable
        new = guarded_two_flag_versions(0, 4)      # guard now reachable
        report = fc.compare_versions(old, new, target="a")

        self.assertTrue(report.has_new_reachable_cycle)
        self.assertEqual([c.cycle for c in report.added_cycles], [("a", "b")])
        self.assertEqual(report.removed_cycles, [])
        self.assertEqual(set(report.new_cycles), {("a", "b")})
        self.assertEqual(report.old_cycles, {})
        # Target matrix: 5 contexts now hit the cycle; 6 stay on a-ok.
        self.assertEqual(report.old_target_cycle_count, 0)
        self.assertEqual(report.new_target_cycle_count, 5)
        m = report.label_matrix
        self.assertEqual(m[("a-ok", "cycle:a->b")], 5)
        self.assertEqual(m[("a-ok", "a-ok")], 6)
        # The minimal changed witness is the region's smallest context.
        self.assertEqual(report.witness, {"x": 0})
        self.assertEqual(
            report.witness_transition[1].kind, "cycle",
        )
        # Report serializes cleanly.
        import json
        text = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn("added_reachable_cycles", text)
        self.assertIn('"cycle": ["a", "b"]', text)

    def test_unchanged_reachable_cycle_is_not_new(self):
        version = guarded_two_flag_versions(0, 4)
        report = fc.compare_versions(version, version, target="a")
        self.assertFalse(report.has_new_reachable_cycle)
        self.assertEqual(report.added_cycles, [])
        self.assertEqual(report.removed_cycles, [])
        # Every cell is identical old/new -> single diagonal bucket per outcome.
        self.assertEqual(report.changed_context_count, 0)
        self.assertIsNone(report.witness)
        # Cycle buckets still present in the diagonal matrix.
        self.assertEqual(report.label_matrix[("cycle:a->b", "cycle:a->b")], 5)
        self.assertEqual(report.label_matrix[("a-ok", "a-ok")], 6)

    def test_new_static_cycle_that_is_unreachable_is_not_flagged(self):
        attrs = [fc.AttributeSpec("x", "int", min_value=0, max_value=10,
                                  missing_allowed=False)]
        old = fc.Version("old", attrs, [fc.FlagSpec("a", [
            fc.Rule(fc.c_true(), "a-ok"),
        ])], target="a")
        # New version adds a cyclic pair guarded by an impossible interval.
        a = fc.FlagSpec("a", [
            fc.Rule(fc.all_of(
                fc.attr_between("x", 999, 1000),
                fc.flag_eq("b", "x"),
            ), "a-cyc"),
            fc.Rule(fc.c_true(), "a-ok"),
        ])
        b = fc.FlagSpec("b", [fc.Rule(fc.flag_eq("a", "a-cyc"), "b")],
                       default="b-ok")
        new = fc.Version("new", attrs, [a, b], target="a")
        report = fc.compare_versions(old, new)
        self.assertFalse(report.has_new_reachable_cycle)
        self.assertEqual(report.added_cycles, [])
        # All contexts still resolve to a-ok in the target.
        self.assertEqual(report.label_matrix[("a-ok", "a-ok")], 11)

    def test_cycle_scan_can_be_disabled(self):
        old = guarded_two_flag_versions(100, 200)
        new = guarded_two_flag_versions(0, 4)
        report = fc.compare_versions(old, new, scan_cycles=False)
        self.assertEqual(report.old_cycles, {})
        self.assertEqual(report.new_cycles, {})
        self.assertFalse(report.has_new_reachable_cycle)
        # Target-level cycle classification still works in the matrix.
        self.assertEqual(report.new_target_cycle_count, 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
