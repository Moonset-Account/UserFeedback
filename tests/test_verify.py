"""Tests for layout verification: findings, recomputation traces, acceptance
pattern, edge rules and mip-level interleaving."""

import json
import os
import sys
import unittest
from dataclasses import replace
from fractions import Fraction as F

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from atlas_guard.fixtures import (  # noqa: E402
    canonical_acceptance_layout,
    clean_layout,
    cross_tenant_unrepairable_layout,
    edge_rule_layout,
    existing_band_layout,
    mip_interpolation_layout,
)
from atlas_guard.geometry import Affine2D, Rect  # noqa: E402
from atlas_guard.model import (  # noqa: E402
    Layout,
    LevelSpec,
    Placement,
    SampleSpec,
    WeightRange,
)
from atlas_guard.verify import (  # noqa: E402
    check_acceptance,
    evaluate_mip_pair,
    mip_pair_weights,
    verify_layout,
)


class CanonicalAcceptanceTests(unittest.TestCase):
    """The task's acceptance layout: finest L0 clean, L1 overflows."""

    def setUp(self):
        self.layout = canonical_acceptance_layout()
        self.report = verify_layout(self.layout)

    def test_exact_finding_count_and_level(self):
        self.assertEqual(self.report.input_issues, [])
        self.assertEqual(len(self.report.findings), 6)
        self.assertTrue(all(f.level == 1 for f in self.report.findings))
        self.assertEqual(self.report.findings_for(level=0), [])

    def test_all_l1_violations_are_uninitialized_gap_cells(self):
        self.assertTrue(all(f.kind == "uninitialized" for f in self.report.findings))
        groups = self.report.offending_groups()
        self.assertEqual(len(groups), 1)
        g = groups[0]
        self.assertEqual(g["texture_id"], "public_a")
        self.assertEqual(g["tenant_id"], "tenant-a")
        self.assertEqual(g["level"], 1)
        self.assertEqual(
            g["cells"],
            [[2, 0], [2, 1], [3, 0], [3, 1]],
        )
        self.assertEqual(
            set(g["sample_ids"]),
            {"sample-q34", "sample-v14", "sample-v34"},
        )

    def test_acceptance_pattern_matches(self):
        a = self.report.acceptance
        self.assertEqual(a.fine_level, 0)
        self.assertEqual(a.coarse_level, 1)
        self.assertTrue(a.fine_clean)
        self.assertEqual(a.coarse_violation_count, 6)
        self.assertTrue(a.matches, msg="\n".join(a.reasons))
        # Explicit re-check with the public helper agrees.
        self.assertTrue(check_acceptance(self.report).matches)

    def test_recomputable_coordinates_are_exact(self):
        by_sample_cell = {
            (f.sample_id, f.cell, f.corner_label): f for f in self.report.findings
        }
        f = by_sample_cell[("sample-q34", (2, 0), "00")]
        self.assertEqual(f.coord, (F(3, 4), F(1, 2)))
        self.assertEqual(f.mapped, (F(5, 2), F(1, 2)))
        self.assertEqual(f.weight, F(1, 4))
        text = f.recompute_text()
        for needle in ("(u, v) = (3/4, 1/2)", "px = 4*u - 1/2",
                       "(px, py) = (5/2, 1/2)", "纹素 (2, 0) 权重 1/4",
                       "未初始化格子"):
            self.assertIn(needle, text)
        # Every finding carries a non-empty deterministic trace and stable id.
        self.assertTrue(all(f.finding_id.startswith("F") for f in self.report.findings))

    def test_report_serializes_to_json(self):
        payload = json.dumps(self.report.to_dict(), ensure_ascii=False)
        decoded = json.loads(payload)
        self.assertEqual(decoded["acceptance"]["matches_acceptance_pattern"], True)
        self.assertEqual(len(decoded["findings"]), 6)
        # Rational weights are strings, not floats.
        self.assertEqual(decoded["findings"][0]["weight"], "1/4")

    def test_text_report_names_texture_level_and_cells(self):
        text = self.report.render_text()
        self.assertIn("public_a", text)
        self.assertIn("级 L1", text)
        self.assertIn("验收模式", text)


class CleanLayoutTests(unittest.TestCase):
    def test_clean_layout_has_no_findings(self):
        report = verify_layout(clean_layout())
        self.assertEqual(report.input_issues, [])
        self.assertEqual(report.findings, [])
        self.assertTrue(report.ok)
        # Clean layout does NOT satisfy the "coarse level bad" acceptance rule.
        self.assertFalse(report.acceptance.matches)


class CrossTenantTests(unittest.TestCase):
    def test_reads_into_other_tenant_are_reported(self):
        report = verify_layout(cross_tenant_unrepairable_layout())
        l1 = report.findings_for(level=1)
        self.assertEqual(len(l1), 2)
        self.assertTrue(all(f.kind == "other_tenant" for f in l1))
        self.assertEqual({f.cell for f in l1}, {(2, 0), (2, 1)})
        for f in l1:
            self.assertEqual(f.texture_id, "public_a")
            self.assertEqual(f.tenant_id, "tenant-a")
            self.assertEqual(f.foreign_textures, ["public_b"])
            self.assertEqual(f.foreign_tenants, ["tenant-b"])
            self.assertIn("public_b", f.recompute_text())
            self.assertIn("其他租户", f.recompute_text())

    def test_acceptance_negative_when_finest_level_already_bad(self):
        report = verify_layout(cross_tenant_unrepairable_layout())
        verdict = check_acceptance(report, fine_level=0, coarse_level=1)
        self.assertFalse(verdict.matches)
        self.assertFalse(verdict.fine_clean)
        self.assertTrue(any("最细级 L0" in r for r in verdict.reasons))


class EdgeRuleTests(unittest.TestCase):
    def test_clamp_to_edge_makes_raw_neighbor_safe(self):
        report = verify_layout(edge_rule_layout("clamp_to_edge"))
        self.assertEqual(report.findings, [])
        ev = report.evaluations[0]
        self.assertEqual(ev.edge_rule, "clamp_to_edge")
        self.assertTrue(all(h.edge_resolved for h in ev.hits))
        rect = Rect(0, 0, 2, 2)
        self.assertTrue(all(rect.contains_cell(*h.read_cell) for h in ev.hits))
        # Raw footprint still shows the crossing neighbor for recomputation.
        raw_cells = {c.cell for c in ev.footprint.corners}
        self.assertIn((2, 0), raw_cells)

    def test_repeat_and_mirror_rules_also_resolve_inside(self):
        for rule in ("repeat", "mirror"):
            with self.subTest(rule=rule):
                report = verify_layout(edge_rule_layout(rule))
                self.assertEqual(report.findings, [], msg=report.render_text())


class MipInterpolationTests(unittest.TestCase):
    def setUp(self):
        self.layout = mip_interpolation_layout()
        self.sample = self.layout.samples[0]

    def test_range_verification_evaluates_both_levels(self):
        report = verify_layout(self.layout)
        levels = sorted(e.level for e in report.evaluations)
        self.assertEqual(levels, [0, 1])
        # L0 maps the shared coordinate exactly onto own center texel.
        l0 = [e for e in report.evaluations if e.level == 0][0]
        self.assertEqual(l0.findings_hits, [])
        self.assertEqual(len(l0.hits), 1)
        self.assertEqual(l0.hits[0].read_cell, (1, 1))
        # L1 straddles into tenant-b.
        l1 = [e for e in report.evaluations if e.level == 1][0]
        self.assertEqual(len(l1.findings_hits), 2)
        self.assertTrue(all(h.classification == "other_tenant" for h in l1.findings_hits))
        self.assertEqual({f.level for f in report.findings}, {1})

    def test_exact_pair_both_nonzero_layers_computed(self):
        pairs = evaluate_mip_pair(self.layout, self.sample, F(1, 2))
        self.assertEqual([ev.level for ev, _ in pairs], [0, 1])
        self.assertEqual([w for _, w in pairs], [F(1, 2), F(1, 2)])
        self.assertEqual(len(pairs[0][0].findings_hits), 0)
        self.assertEqual(len(pairs[1][0].findings_hits), 2)

    def test_integer_mip_omits_zero_weight_layer(self):
        self.assertEqual(mip_pair_weights(F(0)), (0, 1, F(1), F(0)))
        pairs0 = evaluate_mip_pair(self.layout, self.sample, F(0))
        self.assertEqual([ev.level for ev, _ in pairs0], [0])
        self.assertEqual(pairs0[0][1], F(1))
        self.assertEqual(mip_pair_weights(F(1)), (1, 2, F(1), F(0)))
        pairs1 = evaluate_mip_pair(self.layout, self.sample, F(1))
        self.assertEqual([ev.level for ev, _ in pairs1], [1])

    def test_zero_upper_weight_range_excludes_level(self):
        sample = replace(
            self.sample,
            weight_ranges={0: WeightRange(0, 1), 1: WeightRange(0, 0)},
        )
        self.assertEqual(sample.participating_levels(), [0])
        layout = Layout(
            levels=self.layout.levels,
            placements=self.layout.placements,
            samples=[sample],
            free_rects=self.layout.free_rects,
            replicas=self.layout.replicas,
            name=self.layout.name,
        )
        report = verify_layout(layout)
        self.assertEqual([e.level for e in report.evaluations], [0])
        self.assertEqual(report.findings, [])


class ExactRationalTests(unittest.TestCase):
    def test_repeating_rational_coordinates_stay_exact(self):
        levels = [LevelSpec(0, 4, 4)]
        placements = [Placement("a", "ta", 0, Rect(0, 0, 4, 4), "direct")]
        # (1/3, 2/3) -> (1, 2) exactly: map px = 3u, py = 3v.
        sample = SampleSpec(
            "frac", "a", ("1/3", "2/3"),
            maps={0: Affine2D.create(a=3, b=0, e=0, c=0, d=3, f=0)},
        )
        layout = Layout(levels, placements, [sample], [])
        report = verify_layout(layout)
        self.assertEqual(report.findings, [])
        ev = report.evaluations[0]
        self.assertEqual(ev.mapped, (F(1), F(2)))
        self.assertEqual(len(ev.hits), 1)
        self.assertEqual(ev.hits[0].weight, F(1))
        self.assertIn("1/3", ev.footprint.trace(ev.coord, ev.affine)[0])


class ExistingBandTests(unittest.TestCase):
    def test_fine_level_replica_band_keeps_l0_clean_but_l1_still_fails(self):
        layout = existing_band_layout()
        report = verify_layout(layout)
        # L0 boundary sample reads A's rect column and the copied band column.
        self.assertEqual(report.findings_for(level=0), [])
        l1 = report.findings_for(level=1)
        self.assertEqual(len(l1), 2)
        self.assertEqual(
            {(f.kind, f.cell) for f in l1},
            {("other_tenant", (2, 0)), ("other_tenant", (2, 1))},
        )
        self.assertTrue(all(f.foreign_textures == ["public_b"] for f in l1))
        self.assertTrue(report.acceptance.matches)

    def test_removing_the_fine_band_makes_l0_read_uninitialized(self):
        layout = existing_band_layout()
        layout.replicas = []
        report = verify_layout(layout)
        l0 = report.findings_for(level=0)
        self.assertEqual({f.cell for f in l0}, {(2, 0), (2, 1)})
        self.assertTrue(all(f.kind == "uninitialized" for f in l0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
