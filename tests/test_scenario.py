"""End-to-end review scenarios on 12-bit negatives.

The headline scenario reproduces the situation the reviewer asked about:

* the sealed negative was read twice, as groups ``L`` (low exposure, gain 1)
  and ``R`` (high exposure, gain 1 or 2);
* the *only* overlap calibration cells sit in the shoulder, where the emulsion
  clips to ``white = 4080``, so both gain candidates explain them and neither
  is eliminated -- several parameter explanations survive;
* nevertheless different pending pairs reach different strength of conclusion:
  some must be the same original, some must differ, some are genuinely open.

Every number is a 12-bit integer (0..4095) and every verdict is checked
against both the library result and the independent reference implementation.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from exposure_judge import (
    BOTH_POSSIBLE,
    MUST_DIFFER,
    MUST_SAME,
    ExposureModelError,
    Observation,
    ParameterChoice,
    Puzzle,
    analyze,
    puzzle_from_dict,
    verify_pair_witness,
)
from tests.brute_force import ref_verdicts

BLACK = 16
WHITE = 4080


def high_low_puzzle():
    """The headline review request, built directly from Python objects."""

    groups = {
        "L": (ParameterChoice(1, 0),),
        "R": (ParameterChoice(1, 0), ParameterChoice(2, 0)),
    }
    observations = [
        # Shoulder calibration cells: every group clips them to white, so they
        # pin the originals to "at least 4080" without identifying R's gain.
        Observation("cal0", "L", 4080),
        Observation("cal0", "R", 4080),
        Observation("cal1", "L", 4080),
        Observation("cal1", "R", 4080),
        # Pending cells.
        Observation("p", "L", 1200),
        Observation("q", "R", 1200),
        Observation("s", "R", 1200),
        Observation("t", "L", 1200),
        Observation("u", "L", 1300),
    ]
    pairs = [
        ("p", "q"),
        ("q", "s"),
        ("p", "t"),
        ("p", "u"),
        ("q", "u"),
        ("q", "t"),
    ]
    return Puzzle(
        groups=groups,
        observations=observations,
        pairs=pairs,
        rounding="half_up",
        black=BLACK,
        white=WHITE,
        known_originals={"cal0": 4095},
    )


class HeadlineScenarioTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = high_low_puzzle()
        self.report = analyze(self.puzzle)

    def test_both_parameter_explanations_survive(self):
        self.assertTrue(self.report.satisfiable)
        self.assertEqual(len(self.report.assignments), 2)
        gains = sorted(str(a["R"].gain) for a in self.report.assignments)
        self.assertEqual(gains, ["1", "2"])
        self.assertEqual(
            [a["L"] for a in self.report.assignments],
            [ParameterChoice(1, 0), ParameterChoice(1, 0)],
        )

    def test_agrees_with_independent_reference(self):
        reference = ref_verdicts(self.puzzle)
        got = {(p.cell_a, p.cell_b): p.verdict for p in self.report.pairs}
        self.assertEqual(got, reference)

    def test_each_pair_reaches_the_expected_strength(self):
        self.assertEqual(self.report.verdict_for("p", "q"), BOTH_POSSIBLE)
        self.assertEqual(self.report.verdict_for("q", "s"), MUST_SAME)
        self.assertEqual(self.report.verdict_for("p", "t"), MUST_SAME)
        self.assertEqual(self.report.verdict_for("p", "u"), MUST_DIFFER)
        self.assertEqual(self.report.verdict_for("q", "u"), MUST_DIFFER)
        self.assertEqual(self.report.verdict_for("q", "t"), BOTH_POSSIBLE)

    def test_every_witness_replays(self):
        for pair in self.report.pairs:
            if pair.equal_possible:
                ok, problems = verify_pair_witness(self.puzzle, pair, True)
                self.assertTrue(ok, problems)
            if pair.differ_possible:
                ok, problems = verify_pair_witness(self.puzzle, pair, False)
                self.assertTrue(ok, problems)

    def test_the_two_assignments_give_different_sets_for_q(self):
        # Under gain 1, x_q = 1200; under gain 2, x_q = 600.
        pair = next(p for p in self.report.pairs
                    if (p.cell_a, p.cell_b) == ("p", "q"))
        self.assertEqual(pair.equal_witness.originals["q"], 1200)
        self.assertEqual(pair.differ_witness.originals["q"], 600)
        self.assertEqual(pair.equal_witness.originals["p"], 1200)
        self.assertEqual(pair.differ_witness.originals["p"], 1200)

    def test_summary_is_json_serialisable_and_lists_assignments(self):
        payload = self.report.summary()
        text = json.dumps(payload)
        self.assertIn("retained_assignments", payload)
        self.assertEqual(payload["consistent_parameter_assignments"], 2)
        restored = json.loads(text)
        self.assertEqual(len(restored["pairs"]), len(self.puzzle.pairs))

    def test_round_trip_through_json_loading(self):
        request = {
            "groups": {
                "L": {"candidates": [[1, 0]]},
                "R": {"candidates": [[1, 0], [2, 0]]},
            },
            "observations": [
                {"cell": obs.cell, "group": obs.group, "value": obs.value}
                for obs in self.puzzle.observations
            ],
            "known_originals": {"cal0": 4095},
            "pairs": [list(pair) for pair in self.puzzle.pairs],
            "rounding": "half_up",
            "black": BLACK,
            "white": WHITE,
            "original_domain": [0, 4095],
        }
        loaded = puzzle_from_dict(request)
        loaded_report = analyze(loaded)
        self.assertEqual(
            {(p.cell_a, p.cell_b): p.verdict for p in loaded_report.pairs},
            {(p.cell_a, p.cell_b): p.verdict for p in self.report.pairs},
        )


class CalibrationPinsTheAnswerTests(unittest.TestCase):
    """If the overlap region is *not* saturated, only one assignment survives."""

    def test_mid_tone_overlap_kills_the_doubling_candidate(self):
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(1, 0), ParameterChoice(2, 0)),
        }
        observations = [
            # Mid-tone overlap: L says 1000, R says 1000.  Under R = 2x the
            # original would have to be 500, which L would read as 500.
            Observation("cal", "L", 1000),
            Observation("cal", "R", 1000),
            Observation("p", "L", 1000),
            Observation("q", "R", 1000),
        ]
        puzzle = Puzzle(groups=groups, observations=observations,
                        pairs=[("p", "q")], black=0, white=4095)
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 1)
        self.assertEqual(report.assignments[0]["R"], ParameterChoice(1, 0))
        self.assertEqual(report.verdict_for("p", "q"), MUST_SAME)

    def test_mid_tone_overlap_agreeing_with_the_double(self):
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(1, 0), ParameterChoice(2, 0)),
        }
        observations = [
            Observation("cal", "L", 1000),
            Observation("cal", "R", 2000),
            Observation("p", "L", 700),
            Observation("q", "R", 1400),
        ]
        puzzle = Puzzle(groups=groups, observations=observations,
                        pairs=[("p", "q")], black=0, white=4095)
        report = analyze(puzzle)
        self.assertEqual(len(report.assignments), 1)
        self.assertEqual(report.assignments[0]["R"], ParameterChoice(2, 0))
        self.assertEqual(report.verdict_for("p", "q"), MUST_SAME)


class InterleavingTests(unittest.TestCase):
    """Cells and groups interleave: some pixels carry both exposures."""

    def test_shared_pending_cell_ties_two_pairs_together(self):
        # 'm' is a pending cell read by BOTH groups; it is therefore its own
        # calibration constraint and removes the ambiguity for its pairs.
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(1, 0), ParameterChoice(2, 0)),
        }
        observations = [
            Observation("cal", "L", 4080),
            Observation("cal", "R", 4080),
            Observation("m", "L", 900),   # x_m = 900 under L
            Observation("m", "R", 1800),  # x_m = 900 under R = 2x
            Observation("p", "L", 900),
            Observation("q", "R", 1800),
        ]
        puzzle = Puzzle(groups=groups, observations=observations,
                        pairs=[("p", "m"), ("p", "q"), ("m", "q")],
                        black=BLACK, white=WHITE)
        report = analyze(puzzle)
        # 'm' rules out R = x because 900 != 1800.
        self.assertEqual(len(report.assignments), 1)
        self.assertEqual(report.verdict_for("p", "m"), MUST_SAME)
        self.assertEqual(report.verdict_for("m", "q"), MUST_SAME)
        self.assertEqual(report.verdict_for("p", "q"), MUST_SAME)

    def test_alternating_single_group_cells(self):
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(2, 0),),
        }
        observations = [
            Observation("cal", "L", 100),
            Observation("cal", "R", 200),
            Observation("a", "L", 100),
            Observation("b", "R", 200),
            Observation("c", "L", 150),
            Observation("d", "R", 300),
        ]
        puzzle = Puzzle(groups=groups, observations=observations,
                        pairs=[("a", "b"), ("c", "d"), ("a", "c"),
                               ("b", "d")],
                        black=0, white=4095)
        report = analyze(puzzle)
        self.assertEqual(report.verdict_for("a", "b"), MUST_SAME)
        self.assertEqual(report.verdict_for("c", "d"), MUST_SAME)
        self.assertEqual(report.verdict_for("a", "c"), MUST_DIFFER)
        self.assertEqual(report.verdict_for("b", "d"), MUST_DIFFER)

    def test_pair_marked_same_location_but_forced_different(self):
        # Two cells tagged as the same location, but their readings force
        # different originals under the only surviving assignment.
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(2, 0),),
        }
        observations = [
            Observation("cal", "L", 50),
            Observation("cal", "R", 100),
            Observation("mark_a", "L", 50),
            Observation("mark_b", "L", 51),
        ]
        puzzle = Puzzle(groups=groups, observations=observations,
                        pairs=[("mark_a", "mark_b")],
                        black=0, white=4095)
        report = analyze(puzzle)
        self.assertEqual(report.verdict_for("mark_a", "mark_b"), MUST_DIFFER)
        self.assertIsNotNone(report.pairs[0].differ_witness)
        self.assertIsNone(report.pairs[0].equal_witness)


class KnownOriginalTests(unittest.TestCase):
    def test_known_originals_can_pin_every_ambiguous_cell(self):
        puzzle = high_low_puzzle()
        # Pinning 'q' to 600 removes the equal reading but keeps both
        # assignments (each still explains it), so the pair becomes MUST_DIFFER.
        pinned = Puzzle(
            groups=puzzle.groups,
            observations=puzzle.observations,
            pairs=puzzle.pairs,
            rounding=puzzle.rounding,
            black=puzzle.black,
            white=puzzle.white,
            known_originals={**puzzle.known_originals, "q": 600},
        )
        report = analyze(pinned)
        self.assertTrue(report.satisfiable)
        self.assertEqual(report.verdict_for("p", "q"), MUST_DIFFER)

    def test_known_original_must_be_in_range(self):
        puzzle = high_low_puzzle()
        with self.assertRaises(ExposureModelError):
            Puzzle(
                groups=puzzle.groups,
                observations=puzzle.observations,
                pairs=[],
                known_originals={"p": 5000},
            )


class UnsatisfiableReviewTests(unittest.TestCase):
    def test_overlap_with_no_common_original(self):
        groups = {
            "L": (ParameterChoice(1, 0),),
            "R": (ParameterChoice(2, 0),),
        }
        observations = [
            Observation("cal", "L", 1235),
            Observation("cal", "R", 2468),   # 2 * 1235 = 2470, not 2468
        ]
        puzzle = Puzzle(groups=groups, observations=observations, pairs=[],
                        black=0, white=4095)
        report = analyze(puzzle)
        self.assertFalse(report.satisfiable)
        self.assertEqual(len(report.conflict.observations), 2)
        self.assertEqual(
            set(report.conflict.observations),
            {("cal", "L", 1235), ("cal", "R", 2468)},
        )
        # Each member alone is explainable.
        from exposure_judge import Judge

        for drop in range(2):
            subset = list(report.conflict.observations[:drop]
                          + report.conflict.observations[drop + 1:])
            used = {group for _cell, group, _value in subset}
            sub = Puzzle(
                groups={name: choices for name, choices in groups.items()
                        if name in used},
                observations=[Observation(*item) for item in subset],
                pairs=[], black=0, white=4095,
            )
            self.assertTrue(Judge(sub).consistent_assignments())


class CliTests(unittest.TestCase):
    def run_cli(self, payload, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "request.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            return subprocess.run(
                [sys.executable, "-m", "exposure_judge", path, *extra],
                capture_output=True,
                text=True,
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            )

    def payload(self):
        return {
            "groups": {
                "L": {"candidates": [[1, 0]]},
                "R": {"candidates": [[1, 0], [2, 0]]},
            },
            "observations": [
                {"cell": "cal", "group": "L", "value": 4080},
                {"cell": "cal", "group": "R", "value": 4080},
                {"cell": "p", "group": "L", "value": 1200},
                {"cell": "q", "group": "R", "value": 1200},
            ],
            "pairs": [["p", "q"]],
            "black": BLACK,
            "white": WHITE,
            "original_domain": [0, 4095],
        }

    def test_cli_reports_verdicts(self):
        result = self.run_cli(self.payload())
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertTrue(output["satisfiable"])
        self.assertEqual(output["pairs"][0]["verdict"], BOTH_POSSIBLE)

    def test_cli_exit_code_one_when_unsatisfiable(self):
        payload = {
            "groups": {
                "L": {"candidates": [[1, 0]]},
                "R": {"candidates": [[2, 0]]},
            },
            "observations": [
                {"cell": "cal", "group": "L", "value": 1235},
                {"cell": "cal", "group": "R", "value": 2468},
            ],
            "pairs": [],
        }
        result = self.run_cli(payload)
        self.assertEqual(result.returncode, 1, result.stderr)
        output = json.loads(result.stdout)
        self.assertFalse(output["satisfiable"])
        self.assertIn("conflict", output)

    def test_cli_reports_invalid_requests(self):
        payload = self.payload()
        payload["observations"][0]["group"] = "missing"
        result = self.run_cli(payload)
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid request", result.stderr)

    def test_cli_compact_mode(self):
        result = self.run_cli(self.payload(), "--compact")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("\n"), 1)

    def test_cli_verdicts_only(self):
        result = self.run_cli(self.payload(), "--verdicts-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["pairs"][0]["verdict"], BOTH_POSSIBLE)
        self.assertNotIn("equal_witness", output["pairs"][0])
        self.assertNotIn("retained_assignments", output)
        self.assertEqual(output["consistent_parameter_assignments"], 2)

    def test_cli_max_assignments_flag(self):
        payload = self.payload()
        result = self.run_cli(payload, "--max-assignments", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("max_assignments", result.stderr)


if __name__ == "__main__":
    unittest.main()
