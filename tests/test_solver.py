"""Scenario tests for the evidence locator solver.

Covers the normal case, each status branch, dropped channels, mixed paths,
shared-offset enforcement and the joint-exclusion situation the task asks
for: either pulse heard alone localises into the same region, yet joined they
cannot share one origin.
"""

import unittest

import evidence_locator as el


def make_case(sensors, positions, durations, pulse_a, pulse_b, region_of=None):
    positions_objs = []
    for name in positions:
        region = (region_of or {}).get(name)
        positions_objs.append(el.Position(name, region=region))
    return el.solve(
        sensors,
        positions_objs,
        durations,
        [dict(pulse_a), dict(pulse_b)],
    )


class ConsistentSameOriginTests(unittest.TestCase):
    """Records emitted from one position must come back as certain/possible."""

    def test_clean_shared_origin_is_possible_with_witness(self):
        # Two positions, exact windows, known offsets: both pulses fit P1.
        sensors = [("S1", 0), ("S2", 0)]
        durations = {
            "P1": {"S1": 10, "S2": 20},
            "P2": {"S1": 30, "S2": 40},
        }
        analysis = make_case(
            sensors, ["P1", "P2"], durations,
            {"windows": {"S1": (10, 10), "S2": (20, 20)}, "label": "A"},
            {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "possible")
        self.assertIn("P1", analysis.same_origin_positions)
        # Every feasible pair carries a witness that re-audits cleanly.
        problem = el.build_problem(
            sensors, ["P1", "P2"], durations,
            [{"windows": {"S1": (10, 10), "S2": (20, 20)}, "label": "A"},
             {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"}],
        )
        for pair in analysis.possible_pairs:
            el.verify_explanation(problem, pair.explanation)

    def test_single_position_is_certain(self):
        sensors = [("S1", 0), ("S2", 0)]
        durations = {"P1": {"S1": 10, "S2": 20}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (10, 10), "S2": (20, 20)}, "label": "A"},
            {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        self.assertEqual(analysis.same_origin_positions, ("P1",))
        self.assertFalse(analysis.only_when_joint)

    def test_consistent_record_with_shared_unknown_offset(self):
        # One unknown offset per sensor must serve both pulses; here offset 1
        # is the only value that works for both.
        sensors = [("S1", 1, 1), ("S2", 1, 1)]
        durations = {"P1": {"S1": 10, "S2": 20}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (11, 11), "S2": (21, 21)}, "label": "A"},
            {"windows": {"S1": (13, 13), "S2": (23, 23)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        self.assertEqual(analysis.same_origin_positions, ("P1",))


class ContradictoryRecordTests(unittest.TestCase):
    def test_unexplainable_windows_are_contradictory(self):
        sensors = [("S1", 0), ("S2", 0)]
        durations = {"P1": {"S1": 10, "S2": 20}}
        # A's channels demand emission 10 and 30 simultaneously -> impossible.
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (10, 10), "S2": (40, 40)}, "label": "A"},
            {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "contradictory")
        self.assertEqual(analysis.same_origin_positions, ())
        self.assertFalse(analysis.only_when_joint)

    def test_shared_offset_conflict_is_joint_contradiction(self):
        # Each pulse is explainable alone (A pins o_S1 - o_S2 = +2, B pins it
        # to -2 because their two windows are mirrored), but the single shared
        # offset per sensor cannot satisfy both.
        sensors = [("S1", 0, 2), ("S2", 0, 2)]
        durations = {"P1": {"S1": 10, "S2": 10}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (12, 12), "S2": (10, 10)}, "label": "A"},
            {"windows": {"S1": (10, 10), "S2": (12, 12)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "contradictory")
        # Both pulses localise fine on their own -> the reason must name the
        # joint offset conflict, not a pulse-level failure.
        self.assertEqual(analysis.alone_positions["A"], ("P1",))
        self.assertEqual(analysis.alone_positions["B"], ("P1",))
        self.assertIn("shared offset", analysis.reason)


class EliminatedTests(unittest.TestCase):
    def test_no_shared_origin_but_cross_position_works(self):
        # With exact windows the *shape* of a pulse (window differences across
        # sensors) must match a position's duration shape.  A has shape
        # (10, 20) -> spread 10; B has shape (40, 55) -> spread 15.  No single
        # position can carry both shapes, but P1 carries A and P2 carries B.
        sensors = [("S1", 0), ("S2", 0)]
        durations = {
            "P1": {"S1": 10, "S2": 20},   # A's shape
            "P2": {"S1": 40, "S2": 55},   # B's shape
            "P3": {"S1": 10, "S2": 55},   # carries neither
        }
        analysis = make_case(
            sensors, ["P1", "P2", "P3"], durations,
            {"windows": {"S1": (10, 10), "S2": (20, 20)}, "label": "A"},
            {"windows": {"S1": (40, 40), "S2": (55, 55)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "eliminated")
        self.assertEqual(analysis.same_origin_positions, ())
        self.assertEqual(analysis.alone_positions["A"], ("P1",))
        self.assertEqual(analysis.alone_positions["B"], ("P2",))
        self.assertEqual(
            [(p.position_a, p.position_b) for p in analysis.possible_pairs],
            [("P1", "P2")],
        )


class OnlyWhenJointTests(unittest.TestCase):
    """The headline scenario demanded by the task."""

    # Reproducible instance found by randomised search; see README.
    SENSORS = [("S1", 0, 3), ("S2", 0, 3), ("S3", 0, 3)]
    DURATIONS = {
        "P1": {"direct": {"S1": 8, "S2": 2, "S3": 3},
               "reflection": {"S1": 11, "S2": 7, "S3": 7}},
        "P2": {"direct": {"S1": 7, "S2": 7, "S3": 11},
               "reflection": {"S1": 9, "S2": 11, "S3": 12}},
        "P3": {"direct": {"S1": 7, "S2": 9, "S3": 5},
               "reflection": {"S1": 8, "S2": 13, "S3": 7}},
    }
    PULSE_A = {"windows": {"S1": (30, 30), "S2": (30, 31), "S3": (26, 26)},
               "label": "A"}
    PULSE_B = {"windows": {"S1": (14, 15), "S2": (10, 11), "S3": (16, 16)},
               "label": "B"}
    REGION_OF = {"P1": "R", "P2": "R", "P3": "R"}

    def _analyse(self):
        return make_case(
            self.SENSORS, ["P1", "P2", "P3"], self.DURATIONS,
            self.PULSE_A, self.PULSE_B, self.REGION_OF,
        )

    def test_each_pulse_alone_localises_into_the_same_region(self):
        analysis = self._analyse()
        self.assertEqual(analysis.alone_positions["A"], ("P1", "P3"))
        self.assertEqual(analysis.alone_positions["B"], ("P1", "P2"))
        # Both single-pulse localisations land in region R and even share P1.
        self.assertEqual(analysis.common_regions, ("R",))

    def test_joint_analysis_excludes_shared_origin(self):
        analysis = self._analyse()
        self.assertEqual(analysis.status, "eliminated")
        self.assertEqual(analysis.same_origin_positions, ())
        self.assertTrue(analysis.only_when_joint)

    def test_joint_witness_is_cross_position_and_valid(self):
        analysis = self._analyse()
        pairs = [(p.position_a, p.position_b) for p in analysis.possible_pairs]
        self.assertEqual(pairs, [("P3", "P2")])
        problem = el.build_problem(
            self.SENSORS, ["P1", "P2", "P3"], self.DURATIONS,
            [self.PULSE_A, self.PULSE_B],
        )
        el.verify_explanation(problem, analysis.possible_pairs[0].explanation)

    def test_shared_offset_is_what_breaks_the_naive_overlap(self):
        # If the offsets were allowed to differ per pulse, P1 would work for
        # both pulses.  The single shared offset rules it out.
        analysis = self._analyse()
        self.assertNotIn(("P1", "P1"), [
            (p.position_a, p.position_b) for p in analysis.possible_pairs
        ])
        # Explicitly: a naive per-pulse check would have accepted P1/P1.
        problem = el.build_problem(
            self.SENSORS, ["P1", "P2", "P3"], self.DURATIONS,
            [self.PULSE_A, self.PULSE_B],
        )
        from evidence_locator import solver
        self.assertIsNotNone(
            solver._find_witness_alone(problem, problem.pulses[0], "P1", "A")
        )
        self.assertIsNotNone(
            solver._find_witness_alone(problem, problem.pulses[1], "P1", "B")
        )
        self.assertIsNone(solver._find_witness(problem, "P1", "P1"))


class MissingChannelTests(unittest.TestCase):
    def test_dropped_channel_still_localises(self):
        sensors = [("S1", 0), ("S2", 0), ("S3", 0)]
        durations = {"P1": {"S1": 10, "S2": 20, "S3": 30}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (10, 10), "S3": (30, 30)},
             "missing_sensor": "S2", "label": "A"},
            {"windows": {"S1": (12, 12), "S2": (22, 22), "S3": (32, 32)},
             "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        witness = analysis.possible_pairs[0].explanation
        self.assertEqual(witness.missing["A"], "S2")
        self.assertNotIn("S2", witness.paths["A"])

    def test_inferred_dropped_channel(self):
        sensors = [("S1", 0), ("S2", 0)]
        durations = {"P1": {"S1": 10, "S2": 20}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (10, 10)}, "label": "A"},
            {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        self.assertEqual(analysis.possible_pairs[0].explanation.missing["A"], "S2")


class ReflectionPathTests(unittest.TestCase):
    def test_mixed_direct_and_reflection_channels(self):
        sensors = [("S1", 0), ("S2", 0), ("S3", 0)]
        durations = {
            "P1": {"direct": {"S1": 10, "S2": 20, "S3": 30},
                   "reflection": {"S1": 15, "S2": 25, "S3": 35}},
        }
        # Pulse A: S1 direct, S2 via reflection, S3 direct, all at e=100.
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (110, 110), "S2": (125, 125),
                         "S3": (130, 130)}, "label": "A"},
            {"windows": {"S1": (210, 210), "S2": (220, 220),
                         "S3": (230, 230)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        witness = analysis.possible_pairs[0].explanation
        self.assertEqual(witness.paths["A"]["S2"], "reflection")
        self.assertEqual(witness.paths["A"]["S1"], "direct")

    def test_reflection_only_solution(self):
        # Reflection durations differ from direct by different amounts per
        # sensor, so only the reflection path lets both channels agree on one
        # emission instant.
        sensors = [("S1", 0), ("S2", 0)]
        durations = {
            "P1": {"direct": {"S1": 10, "S2": 20},
                   "reflection": {"S1": 15, "S2": 30}},
        }
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (115, 115), "S2": (130, 130)}, "label": "A"},
            {"windows": {"S1": (115, 115), "S2": (130, 130)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        witness = analysis.possible_pairs[0].explanation
        self.assertEqual(set(witness.paths["A"].values()), {"reflection"})
        self.assertEqual(witness.emission["A"], 100)


class WindowBoundingTests(unittest.TestCase):
    def test_window_width_absorbs_offset_slack(self):
        # A two-unit-wide window lets an unknown offset hide; the witness still
        # lands every arrival inside its window.
        sensors = [("S1", 0, 2)]
        durations = {"P1": {"S1": 10}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (10, 12)}, "label": "A"},
            {"windows": {"S1": (20, 22)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "certain")
        witness = analysis.possible_pairs[0].explanation
        problem = el.build_problem(
            sensors, ["P1"], durations,
            [{"windows": {"S1": (10, 12)}, "label": "A"},
             {"windows": {"S1": (20, 22)}, "label": "B"}],
        )
        el.verify_explanation(problem, witness)
        # Both pulses must use the SAME offset value.
        self.assertEqual(set(witness.offsets.values()), {witness.offsets["S1"]})

    def test_out_of_window_rejected(self):
        # The offset range [0, 0] cannot bridge a one-unit arrival mismatch.
        sensors = [("S1", 0), ("S2", 0)]
        durations = {"P1": {"S1": 10, "S2": 20}}
        analysis = make_case(
            sensors, ["P1"], durations,
            {"windows": {"S1": (11, 11), "S2": (20, 20)}, "label": "A"},
            {"windows": {"S1": (20, 20), "S2": (20, 20)}, "label": "B"},
        )
        self.assertEqual(analysis.status, "contradictory")


class VerifyExplanationTests(unittest.TestCase):
    SENSORS = [("S1", 0), ("S2", 0)]
    DURATIONS = {"P1": {"S1": 10, "S2": 20}}
    PULSES = [
        {"windows": {"S1": (10, 10), "S2": (20, 20)}, "label": "A"},
        {"windows": {"S1": (12, 12), "S2": (22, 22)}, "label": "B"},
    ]

    def setUp(self):
        self.problem = el.build_problem(
            self.SENSORS, ["P1"], self.DURATIONS, self.PULSES
        )

    def test_valid_witness_passes(self):
        analysis = el.analyse(self.problem)
        el.verify_explanation(self.problem, analysis.possible_pairs[0].explanation)

    def test_out_of_window_witness_rejected(self):
        analysis = el.analyse(self.problem)
        good = analysis.possible_pairs[0].explanation
        bad = el.Explanation(
            positions=good.positions,
            emission={"A": good.emission["A"] + 100, "B": good.emission["B"]},
            offsets=good.offsets,
            paths=good.paths,
            missing=good.missing,
        )
        with self.assertRaises(ValueError):
            el.verify_explanation(self.problem, bad)

    def test_offset_out_of_range_rejected(self):
        analysis = el.analyse(self.problem)
        good = analysis.possible_pairs[0].explanation
        bad = el.Explanation(
            positions=good.positions,
            emission=good.emission,
            offsets={"S1": 5, "S2": 5},  # declared range is exactly 0
            paths=good.paths,
            missing=good.missing,
        )
        with self.assertRaises(ValueError):
            el.verify_explanation(self.problem, bad)

    def test_wrong_path_rejected(self):
        problem = el.build_problem(
            [("S1", 0), ("S2", 0)],
            ["P1"],
            {"P1": {"direct": {"S1": 10, "S2": 20},
                    "reflection": {"S1": 11, "S2": 21}}},
            self.PULSES,
        )
        analysis = el.analyse(problem)
        good = analysis.possible_pairs[0].explanation
        bad_paths = {side: dict(m) for side, m in good.paths.items()}
        bad_paths["A"]["S1"] = "reflection"  # now arrival is off by 1
        bad = el.Explanation(
            positions=good.positions,
            emission=good.emission,
            offsets=good.offsets,
            paths=bad_paths,
            missing=good.missing,
        )
        with self.assertRaises(ValueError):
            el.verify_explanation(problem, bad)


if __name__ == "__main__":
    unittest.main()
