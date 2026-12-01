"""Tests for joint infeasibility: minimal unsat cores and the precise
distinction between resolution-rounding/clock conflicts and true time reversal.

Every conflict scenario also asserts the statement's key condition: each file
is explainable on its own, and only the joint session constraints fail.
"""

import unittest

import forensic_ts
from forensic_ts import diagnose
from forensic_ts.api import check_file
from forensic_ts.compile import is_candidate_feasible
from forensic_ts.synthetic import (
    build_rounding_conflict_scenario,
    build_reversal_conflict_scenario,
    build_interleaved_scenario,
)


class TestReversalConflict(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = build_reversal_conflict_scenario()
        cls.batch = cls.sc.batch
        cls.report = diagnose(cls.batch, cls.batch.channel, cls.batch.tools[0])
        cls.result = forensic_ts.solve_batch(cls.batch)

    def test_batch_jointly_inconsistent(self):
        self.assertFalse(self.result.consistent)
        self.assertEqual(len(self.result.explanations), 0)
        self.assertIsNotNone(self.report)

    def test_classified_as_true_reversal(self):
        assert self.report is not None
        self.assertEqual(self.report.kind, "reversal")
        rev = [f for f in self.report.findings if f.kind == "completion_reversal"]
        self.assertEqual(len(rev), 1)
        self.assertEqual(rev[0].forced_gap_seconds, 1)
        self.assertIn("first-in-list>second-in-list", rev[0].constraint_id or "")

    def test_core_is_exactly_the_two_deciding_observations(self):
        assert self.report is not None
        self.assertEqual(
            sorted(self.report.core_ids),
            ["first-in-list@M2-DST:modified", "second-in-list@M2-DST:modified"],
        )

    def test_core_is_minimal(self):
        """Removing any single core observation must restore feasibility."""
        assert self.report is not None
        tool = self.batch.tools[0]
        for removed in self.report.core:
            core_minus = [o for o in self.report.core if o.obs_id != removed.obs_id]
            self.assertTrue(
                is_candidate_feasible(
                    self.batch, self.batch.channel, tool, obs_list=core_minus
                ),
                f"core element {removed.obs_id} was not necessary",
            )

    def test_each_file_is_explainable_alone(self):
        tool = self.batch.tools[0]
        for fid in self.batch.files:
            rep = check_file(
                self.batch, fid, channel=self.batch.channel, tool=tool,
            )
            self.assertTrue(rep.explainable, f"{fid} should have a per-file explanation")
            candidate = next(c for c in rep.candidates if c.tool_id == tool.id)
            self.assertTrue(candidate.feasible, candidate.reason)
            self.assertTrue(candidate.explanation.verified)

    def test_solve_result_carries_diagnosis_and_per_file(self):
        self.assertEqual(len(self.result.diagnoses), 1)
        d = self.result.diagnoses[0]
        self.assertEqual(d.kind, "reversal")
        for fid in self.batch.files:
            self.assertTrue(self.result.file_reports[fid].explainable)

    def test_report_render_mentions_distinction(self):
        assert self.report is not None
        text = self.report.render()
        self.assertIn("真实时间倒序", text)
        self.assertIn("不可同时成立", text)


class TestRoundingOffsetConflict(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = build_rounding_conflict_scenario()
        cls.batch = cls.sc.batch
        cls.report = diagnose(cls.batch, cls.batch.channel, cls.batch.tools[0])
        cls.result = forensic_ts.solve_batch(cls.batch)

    def test_jointly_inconsistent_but_each_file_explainable(self):
        self.assertFalse(self.result.consistent)
        for fid in self.batch.files:
            rep = check_file(
                self.batch, fid, channel=self.batch.channel, tool=self.batch.tools[0],
            )
            self.assertTrue(rep.explainable, fid)

    def test_classified_as_rounding_not_reversal(self):
        assert self.report is not None
        self.assertEqual(self.report.kind, "rounding")
        self.assertFalse(
            any(f.kind.endswith("reversal") for f in self.report.findings),
            self.report.render(),
        )
        self.assertTrue(
            any(f.kind == "rounding_network" for f in self.report.findings),
        )
        self.assertFalse(self.report.relaxation["evidence_network_feasible"])

    def test_core_observations_are_all_timestamp_readings(self):
        assert self.report is not None
        self.assertGreaterEqual(len(self.report.core), 2)
        for o in self.report.core:
            self.assertEqual(o.field.value, "modified")
            self.assertIn(o.medium, ("M1-SRC", "M2-DST", "M3-IMG"))

    def test_core_minimal(self):
        assert self.report is not None
        tool = self.batch.tools[0]
        for removed in self.report.core:
            core_minus = [o for o in self.report.core if o.obs_id != removed.obs_id]
            self.assertTrue(
                is_candidate_feasible(
                    self.batch, self.batch.channel, tool, obs_list=core_minus
                ),
                f"core element {removed.obs_id} not necessary",
            )

    def test_disjoint_offset_requirements_are_numeric(self):
        # The two files demand disjoint fixed-offset sub-ranges on M2-DST:
        # alpha d in [0,9], beta d in [20,29] under the generated truth.
        # The report's negative-cycle evidence must contain observation tags.
        assert self.report is not None
        finding = next(f for f in self.report.findings if f.kind == "rounding_network")
        cycle = finding.evidence["negative_cycle"]
        self.assertTrue(cycle)
        tagged_obs = {edge["observation"].split("|")[0] for edge in cycle if edge["observation"]}
        self.assertTrue(tagged_obs)


class TestSequentialInterleavingConflict(unittest.TestCase):
    def test_sequential_channel_gap_is_reported_as_reversal(self):
        sc = build_interleaved_scenario(sequential=True)
        batch = sc.batch
        report = diagnose(batch, batch.channel, batch.tools[0])
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.kind, "reversal")
        seq = [f for f in report.findings if f.kind == "channel_interleaving_reversal"]
        self.assertTrue(seq, report.render())
        gaps = {f.forced_gap_seconds for f in seq}
        self.assertIn(10, gaps)  # e1=R+150 vs s2=R+140 (and e0 vs s1)
        # The minimal core names the decisive f1/f2 pair.
        self.assertIn("f1@M2-DST:modified", report.core_ids)
        self.assertIn("f2@M2-DST:created", report.core_ids)

    def test_interleaved_without_sequential_rule_is_consistent(self):
        sc = build_interleaved_scenario(sequential=False)
        result = forensic_ts.solve_batch(sc.batch)
        self.assertTrue(result.consistent, result.summary())


if __name__ == "__main__":
    unittest.main()
