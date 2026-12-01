"""Boundary tests: rounding bucket edges, offset endpoints, missing items,
invalid observed values and resolution-vs-order discrimination at the unit level."""

import unittest

from forensic_ts import (
    Batch,
    CopyTool,
    Explanation,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RuleKind,
    RoundingMode,
    RoundingSpec,
    Witness,
    diagnose,
    evaluate_candidate,
    solve_batch,
    verify_explanation,
)
from forensic_ts.synthetic import R0


def two_media(*, d_created=RoundingSpec(RoundingMode.EXACT, 1),
             d_modified=RoundingSpec(RoundingMode.FLOOR, 2),
             d_offset=Interval(0, 0),
             s_offset=Interval(0, 0)):
    return [
        MediumProfile("S", RoundingSpec(RoundingMode.EXACT, 1),
                       RoundingSpec(RoundingMode.EXACT, 1), s_offset),
        MediumProfile("D", d_created, d_modified, d_offset),
    ]


CP_DEFAULT = CopyTool("cp-default", RuleKind.TRANSFER_START, RuleKind.TRANSFER_END)


def make_batch(observations, media=None, files=("f1",), tools=None, **kw):
    return Batch(
        media=media or two_media(),
        files=list(files),
        observations=observations,
        tools=[CP_DEFAULT] if tools is None else tools,
        channel=("S", "D"),
        **kw,
    )


class TestRoundingBoundaries(unittest.TestCase):
    def test_floor_bucket_upper_edge_still_reproduces_observation(self):
        # D modified is floor@2 with exact clock: observed R+100 means the true
        # end instant may be R+100 or the inclusive upper edge R+101.
        batch = make_batch([
            Observation("f1", "D", Field.CREATED, R0 + 90),
            Observation("f1", "D", Field.MODIFIED, R0 + 100),
        ])
        expl, infeas = evaluate_candidate(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNone(infeas)
        assert expl is not None
        self.assertEqual(verify_explanation(batch, expl), [])

        expl.witness.ends["f1"] = R0 + 101  # upper bucket edge
        self.assertEqual(verify_explanation(batch, expl), [])

        expl.witness.ends["f1"] = R0 + 102  # next bucket -> must fail
        violations = verify_explanation(batch, expl)
        self.assertTrue(any("rounded" in v for v in violations), violations)

    def test_rounding_absorbs_same_bucket_apparent_tie(self):
        # Two manifest files whose end timestamps fall in the SAME 2-second
        # bucket: the required order e0 <= e1 is satisfiable even though the
        # displayed values are equal (no reversal).
        batch = make_batch(
            [
                Observation("f0", "D", Field.CREATED, R0 + 98),
                Observation("f0", "D", Field.MODIFIED, R0 + 100),
                Observation("f1", "D", Field.CREATED, R0 + 99),
                Observation("f1", "D", Field.MODIFIED, R0 + 100),
            ],
            files=("f0", "f1"),
        )
        result = solve_batch(batch, check_files=False)
        self.assertTrue(result.consistent, result.summary())
        expl = result.best
        assert expl is not None
        self.assertLessEqual(expl.witness.ends["f0"], expl.witness.ends["f1"])

    def test_apparent_inversion_beyond_rounding_slack_is_rejected(self):
        # Same displayed ordering inversion but separated by a full bucket gap:
        # f0 end bucket [R+102,R+103] vs f1 end bucket [R+100,R+101].
        batch = make_batch(
            [
                Observation("f0", "D", Field.CREATED, R0 + 100),
                Observation("f0", "D", Field.MODIFIED, R0 + 102),
                Observation("f1", "D", Field.CREATED, R0 + 98),
                Observation("f1", "D", Field.MODIFIED, R0 + 100),
            ],
            files=("f0", "f1"),
        )
        report = diagnose(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.kind, "reversal")
        self.assertEqual(report.findings[0].forced_gap_seconds, 1)


class TestOffsetIntervalEndpoints(unittest.TestCase):
    def test_offset_endpoints_are_inclusive(self):
        media = two_media(
            d_modified=RoundingSpec(RoundingMode.EXACT, 1),
            d_offset=Interval(-7, 7),
        )
        batch = make_batch(
            [Observation("f1", "D", Field.MODIFIED, R0 + 100)],
            media=media,
        )
        expl, infeas = evaluate_candidate(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNone(infeas)
        assert expl is not None

        base_starts = dict(expl.witness.starts)
        base_anchors = dict(expl.witness.anchor_values)

        def witness_with(offset_d, end):
            return Explanation(
                channel=("S", "D"), tool_id=CP_DEFAULT.id, tool=CP_DEFAULT,
                session_start=Interval(0, 0), session_end=Interval(0, 0),
                outer_range=Interval(0, 0), variable_bounds={},
                witness=Witness(
                    offsets={"D": offset_d},
                    starts=dict(base_starts),
                    ends={"f1": end},
                    anchor_values=dict(base_anchors),
                ),
            )

        # Upper endpoint d=+7 with e = o - d.
        self.assertEqual(
            verify_explanation(batch, witness_with(7, R0 + 93)), [])
        # Lower endpoint d=-7 with e = o - d.
        self.assertEqual(
            verify_explanation(batch, witness_with(-7, R0 + 107)), [])
        # Outside the declared interval must be flagged.
        violations = verify_explanation(batch, witness_with(8, R0 + 92))
        self.assertTrue(any("outside interval" in v for v in violations), violations)


class TestMissingAndInvalid(unittest.TestCase):
    def test_explicit_none_observations_carry_no_constraint(self):
        batch = make_batch([
            Observation("f1", "S", Field.CREATED, None),
            Observation("f1", "D", Field.MODIFIED, None),
        ])
        result = solve_batch(batch, check_files=False)
        self.assertTrue(result.consistent, result.summary())
        self.assertTrue(result.best.verified)

    def test_off_grid_observed_value_is_rounding_conflict(self):
        media = two_media(d_modified=RoundingSpec(RoundingMode.FLOOR, 2))
        batch = make_batch(
            [Observation("f1", "D", Field.MODIFIED, R0 + 101)],  # odd, off grid
            media=media,
        )
        expl, infeas = evaluate_candidate(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNone(expl)
        assert infeas is not None
        self.assertEqual(infeas.reason, "invalid_observation")

        report = diagnose(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.kind, "rounding")
        self.assertEqual(report.core[0].obs_id, "f1@D:modified")
        self.assertTrue(any(f.kind == "invalid_observed_value" for f in report.findings))

    def test_diagnose_feasible_candidate_returns_none(self):
        from forensic_ts.synthetic import build_consistent_three_media_scenario
        sc = build_consistent_three_media_scenario()
        report = diagnose(sc.batch, sc.batch.channel, "cp-p")
        self.assertIsNone(report)


class TestStrictOrder(unittest.TestCase):
    def test_strict_order_rejects_equal_forced_completion(self):
        # Exact 1s clocks pin both completion instants to the same second:
        # non-strict order (e0 <= e1) is satisfied by equality, but strict
        # manifest order (e0 + 1 <= e1) is a genuine 1-second reversal.
        media = two_media(d_modified=RoundingSpec(RoundingMode.EXACT, 1))
        batch = make_batch(
            [
                Observation("f0", "D", Field.MODIFIED, R0 + 100),
                Observation("f1", "D", Field.MODIFIED, R0 + 100),
            ],
            files=("f0", "f1"),
            media=media,
        )
        self.assertTrue(solve_batch(batch, check_files=False).consistent)

        batch.strict_completion_order = True
        report = diagnose(batch, ("S", "D"), CP_DEFAULT)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.kind, "reversal")
        self.assertTrue(
            any((f.constraint_id or "").startswith("strict_completion_order")
                and f.forced_gap_seconds == 1
                for f in report.findings),
            report.render(),
        )


if __name__ == "__main__":
    unittest.main()
