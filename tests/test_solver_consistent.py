"""End-to-end tests for the consistent three-media synthetic scenario."""

import unittest

from forensic_ts import (
    Anchor,
    Batch,
    CopyTool,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RuleKind,
    RoundingMode,
    RoundingSpec,
    solve_batch,
    verify_explanation,
)
from forensic_ts.synthetic import (
    build_consistent_three_media_scenario,
    build_interleaved_scenario,
    emit,
    R0,
)


class TestConsistentThreeMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = build_consistent_three_media_scenario()
        cls.result = solve_batch(cls.scenario.batch)

    def test_ground_truth_data_is_self_consistent(self):
        """The generator's own truth assignment must verify against observations."""
        expl = self.scenario.ground_truth_explanation()
        violations = verify_explanation(self.scenario.batch, expl)
        self.assertEqual(violations, [], "\n".join(violations))

    def test_batch_is_consistent_and_true_tool_is_returned(self):
        self.assertTrue(self.result.consistent)
        tool_ids = self.result.feasible_tool_ids()
        # cp-p and rsync-a share the identical two-field rule pair, so both
        # must be returned; the generated truth tool must be among them.
        self.assertIn("cp-p", tool_ids)
        self.assertIn("rsync-a", tool_ids)
        self.assertGreaterEqual(len(self.result.explanations), 2)

    def test_every_returned_witness_verifies(self):
        for expl in self.result.explanations:
            self.assertTrue(expl.verified)
            violations = verify_explanation(self.scenario.batch, expl)
            self.assertEqual(
                violations, [],
                f"{expl.channel} {expl.tool_id}:\n" + "\n".join(violations),
            )

    def test_witness_values_are_integer_seconds_and_offsets_in_range(self):
        for expl in self.result.explanations:
            w = expl.witness
            for mid, d in w.offsets.items():
                self.assertIsInstance(d, int)
                prof = self.scenario.batch.media_by_id[mid]
                self.assertTrue(prof.offset.contains(d))
            self.assertEqual(set(w.starts), set(self.scenario.batch.files))
            self.assertEqual(set(w.ends), set(self.scenario.batch.files))
            for fid in self.scenario.batch.files:
                self.assertIsInstance(w.starts[fid], int)
                self.assertIsInstance(w.ends[fid], int)
                self.assertLessEqual(w.starts[fid], w.ends[fid])

    def test_session_range_contains_ground_truth_session(self):
        truth = self.scenario.truth
        t_start = min(truth["starts"].values())
        t_end = max(truth["ends"].values())
        # Only the generating tool's explanation uses the same variable
        # semantics as the ground-truth session; alternative rule pairs may
        # interpret end/start anchors differently and are checked by
        # witness verification instead.
        true_expl = next(e for e in self.result.explanations if e.tool_id == truth["tool_id"])
        self.assertLessEqual(true_expl.session_start.lo, t_start)
        self.assertGreaterEqual(true_expl.session_start.hi, t_start)
        self.assertLessEqual(true_expl.session_end.lo, t_end)
        self.assertGreaterEqual(true_expl.session_end.hi, t_end)

    def test_missing_items_are_present_and_ignored(self):
        obs = self.scenario.batch.observations
        none_rows = [o for o in obs if o.value is None]
        self.assertTrue(any(o.medium == "M2-DST" and o.file == "sqlite.db"
                            and o.field is Field.MODIFIED for o in none_rows))
        ids = {(o.file, o.medium, o.field) for o in obs}
        # Wholly absent directory rows.
        self.assertNotIn(("photo.jpg", "M3-IMG", Field.CREATED), ids)
        self.assertNotIn(("sqlite.db", "M1-SRC", Field.CREATED), ids)

    def test_result_serializes_to_dict(self):
        payload = self.result.to_dict()
        self.assertTrue(payload["consistent"])
        self.assertIn("feasible_candidates", payload)
        self.assertIn("per_file", payload)
        self.assertEqual(set(payload["per_file"]), set(self.scenario.batch.files))
        for fid, rep in payload["per_file"].items():
            self.assertTrue(rep["explainable"], fid)

    def test_summary_mentions_tools_and_witness(self):
        text = self.result.summary()
        self.assertIn("cp-p", text)
        self.assertIn("整数秒见证", text)
        self.assertIn("会话起点范围", text)


class TestInterleavedConsistent(unittest.TestCase):
    def test_exact_pinned_witness_matches_truth(self):
        sc = build_interleaved_scenario(sequential=False)
        result = solve_batch(sc.batch)
        self.assertTrue(result.consistent, result.summary())
        self.assertEqual(len(result.explanations), 1)
        expl = result.best
        self.assertEqual(expl.tool_id, "cp-default")
        # Exact 1-second grids + zero offset intervals pin every transfer time.
        self.assertEqual(expl.session_start.as_tuple(), (R0 + 100, R0 + 100))
        self.assertEqual(expl.session_end.as_tuple(), (R0 + 160, R0 + 160))
        for fid in ("f0", "f1", "f2"):
            self.assertEqual(expl.witness.starts[fid], sc.truth["starts"][fid])
            self.assertEqual(expl.witness.ends[fid], sc.truth["ends"][fid])
        self.assertTrue(expl.verified)


class TestChannelEnumeration(unittest.TestCase):
    def test_channel_none_enumerates_ordered_pairs(self):
        media = [
            MediumProfile("A", RoundingSpec(RoundingMode.EXACT, 1),
                          RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0)),
            MediumProfile("B", RoundingSpec(RoundingMode.EXACT, 1),
                          RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0)),
        ]
        files = ["f1"]
        tool = CopyTool(
            "t", RuleKind.TRANSFER_START, RuleKind.TRANSFER_END,
        )
        obs = [
            Observation("f1", "A", Field.CREATED, R0 + 10),
            Observation("f1", "A", Field.MODIFIED, R0 + 11),
            Observation("f1", "B", Field.CREATED, R0 + 10),
            Observation("f1", "B", Field.MODIFIED, R0 + 11),
        ]
        batch = Batch(media=media, files=files, observations=obs, tools=[tool])
        result = solve_batch(batch, check_files=False)
        self.assertTrue(result.consistent)
        channels = {tuple(e.channel) for e in result.explanations}
        # Both ordered pairs are structurally feasible for this symmetric data.
        self.assertIn(("A", "B"), channels)
        self.assertIn(("B", "A"), channels)


if __name__ == "__main__":
    unittest.main()
