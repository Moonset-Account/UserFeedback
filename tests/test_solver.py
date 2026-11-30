"""Tests for the exposure judge: verdicts, ambiguity, conflict cores, replay."""

import random
import unittest
from fractions import Fraction

from exposure_judge import (
    BOTH_POSSIBLE,
    MUST_DIFFER,
    MUST_SAME,
    Judge,
    Observation,
    ParameterChoice,
    Puzzle,
    TooManyAssignments,
    analyze,
    replay_conflict,
    verify_pair_witness,
    verify_solution,
)
from tests.brute_force import ref_assignments, ref_subset_satisfiable, ref_verdicts


def build(groups, observations, pairs, **kwargs):
    return Puzzle(
        groups=groups,
        observations=observations,
        pairs=pairs,
        **kwargs,
    )


def verdicts(report):
    return {(p.cell_a, p.cell_b): p.verdict for p in report.pairs}


class BasicsTests(unittest.TestCase):
    def test_single_assignment_must_same(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [Observation("p", "A", 5), Observation("q", "B", 10)],
            [("p", "q")],
        )
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 1)
        self.assertEqual(verdicts(report), {("p", "q"): MUST_SAME})
        self.assertTrue(report.sample is not None)
        ok, problems = verify_solution(
            puzzle, report.sample.parameters, report.sample.originals
        )
        self.assertTrue(ok, problems)

    def test_must_differ(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 5), Observation("q", "A", 9)],
            [("p", "q")],
        )
        report = analyze(puzzle)
        self.assertEqual(verdicts(report), {("p", "q"): MUST_DIFFER})

    def test_both_possible_and_force_equality_together(self):
        # A is the identity; B may be x or x+1.  Both assignments are
        # calibration-consistent because B's readings are explainable either
        # way.  p is pinned by A; q and r are both B readings of 11.
        puzzle = build(
            {"A": (ParameterChoice(1, 0),),
             "B": (ParameterChoice(1, 0), ParameterChoice(1, 1))},
            [
                Observation("p", "A", 10),
                Observation("q", "B", 11),
                Observation("r", "B", 11),
            ],
            [("p", "q"), ("p", "r"), ("q", "r")],
        )
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 2)
        self.assertEqual(verdicts(report), {
            ("p", "q"): BOTH_POSSIBLE,
            ("p", "r"): BOTH_POSSIBLE,
            ("q", "r"): MUST_SAME,
        })

    def test_all_three_verdicts_in_one_request(self):
        # L identity; R may be x or 2x.  The overlap cell is pinned by a known
        # original and saturated at white, so it cannot discriminate.  The
        # remaining readings are explainable under both R candidates.
        puzzle = build(
            {
                "L": (ParameterChoice(1, 0),),
                "R": (ParameterChoice(1, 0), ParameterChoice(2, 0)),
            },
            [
                Observation("cal", "L", 4095),
                Observation("cal", "R", 4095),
                Observation("p", "L", 10),
                Observation("s", "L", 20),
                Observation("q", "R", 10),
                Observation("r", "R", 10),
            ],
            [("p", "q"), ("q", "r"), ("p", "s")],
            known_originals={"cal": 4095},
        )
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 2)
        self.assertEqual(verdicts(report), {
            ("p", "q"): BOTH_POSSIBLE,   # R=x: same; R=2x: 10 vs 5
            ("q", "r"): MUST_SAME,        # same group, same reading
            ("p", "s"): MUST_DIFFER,      # identity group, 10 vs 20
        })
        for pair in report.pairs:
            ok, problems = verify_pair_witness(
                puzzle, pair, want_equal=pair.equal_possible
            ) if pair.equal_possible else (True, [])
            self.assertTrue(ok, problems)
            if pair.differ_possible:
                ok, problems = verify_pair_witness(puzzle, pair, want_equal=False)
                self.assertTrue(ok, problems)

    def test_halving_gain_with_rounding_rule_matters(self):
        # A is the identity with reading 7, so x_p = 7.  H = x/2:
        #   half_up:  round(x/2) = 3  <=>  x in {5, 6}   -> 7 impossible
        #   floor:    floor(x/2) = 3  <=>  x in {6, 7}   -> equality possible
        #   ceil:     ceil(x/2)  = 3  <=>  x in {5, 6}   -> 7 impossible
        groups = {
            "A": (ParameterChoice(1, 0),),
            "H": (ParameterChoice("1/2", 0),),
        }
        observations = [Observation("p", "A", 7), Observation("q", "H", 3)]
        pairs = [("p", "q")]

        half_up = Puzzle(groups=groups, observations=observations, pairs=pairs,
                         rounding="half_up")
        self.assertEqual(verdicts(analyze(half_up)),
                         {("p", "q"): MUST_DIFFER})

        floor = Puzzle(groups=groups, observations=observations, pairs=pairs,
                       rounding="floor")
        self.assertEqual(verdicts(analyze(floor)),
                         {("p", "q"): BOTH_POSSIBLE})

        ceil = Puzzle(groups=groups, observations=observations, pairs=pairs,
                      rounding="ceil")
        self.assertEqual(verdicts(analyze(ceil)),
                         {("p", "q"): MUST_DIFFER})

    def test_rounding_rule_can_flip_equality_existence(self):
        # A pins x_p = 3; H = x/2 reads 2.
        #   half_up:   round(x/2) = 2  <=>  x in {3, 4}   -> equal or differ
        #   half_down: ceil(x/2 - 1/2) = 2  <=>  x in {4, 5} -> 3 impossible
        groups = {
            "A": (ParameterChoice(1, 0),),
            "H": (ParameterChoice("1/2", 0),),
        }
        observations = [Observation("p", "A", 3), Observation("q", "H", 2)]
        pairs = [("p", "q")]

        half_down = Puzzle(groups=groups, observations=observations, pairs=pairs,
                           rounding="half_down")
        self.assertEqual(verdicts(analyze(half_down)),
                         {("p", "q"): MUST_DIFFER})
        half_up = Puzzle(groups=groups, observations=observations, pairs=pairs,
                         rounding="half_up")
        self.assertEqual(verdicts(analyze(half_up)),
                         {("p", "q"): BOTH_POSSIBLE})


class CalibrationTests(unittest.TestCase):
    def test_overlap_cells_share_one_original(self):
        # A: x -> x, B: x -> 2x.  The overlap cell must be explained by one x.
        puzzle = build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [
                Observation("cal", "A", 1234),
                Observation("cal", "B", 2468),
            ],
            [],
        )
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(report.sample.originals["cal"], 1234)

    def test_overlap_cells_disagree_is_unsat(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [
                Observation("cal", "A", 1234),
                Observation("cal", "B", 2469),
            ],
            [],
        )
        report = analyze(puzzle)
        self.assertFalse(report.satisfiable)
        self.assertIsNotNone(report.conflict)

    def test_overlap_with_known_original(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [
                Observation("cal", "A", 1234),
                Observation("cal", "B", 2468),
            ],
            [],
            known_originals={"cal": 1234},
        )
        self.assertTrue(analyze(puzzle).satisfiable)

    def test_known_original_wrong_value_makes_unsat(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [
                Observation("cal", "A", 1234),
                Observation("cal", "B", 2468),
            ],
            [],
            known_originals={"cal": 1000},
        )
        report = analyze(puzzle)
        self.assertFalse(report.satisfiable)

    def test_known_original_can_rule_out_a_parameter_assignment(self):
        # B = x + 5 with x in {0..9}; the known original pins x, leaving one
        # assignment and one value.
        puzzle = build(
            {"A": (ParameterChoice(1, 0),),
             "B": (ParameterChoice(1, 5), ParameterChoice(1, 6))},
            [
                Observation("cal", "A", 4),
                Observation("cal", "B", 10),
            ],
            [],
            known_originals={"cal": 4},
        )
        report = analyze(puzzle)
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 1)
        self.assertEqual(report.assignments[0]["B"], ParameterChoice(1, 6))

    def test_clamp_black_and_white(self):
        # With white=100, gain 2 saturates any x >= 50 to 100.
        puzzle = build(
            {"A": (ParameterChoice(2, 0),)},
            [Observation("p", "A", 100), Observation("q", "A", 100)],
            [("p", "q")],
            white=100,
        )
        report = analyze(puzzle)
        self.assertEqual(verdicts(report), {("p", "q"): BOTH_POSSIBLE})
        witness = report.pairs[0].differ_witness
        self.assertIsNotNone(witness)
        self.assertNotEqual(witness.originals["p"], witness.originals["q"])
        self.assertTrue(all(v >= 50 for v in
                            (witness.originals["p"], witness.originals["q"])))

    def test_clamp_allows_must_same(self):
        puzzle = build(
            {"A": (ParameterChoice(2, 0),)},
            [Observation("p", "A", 100), Observation("q", "A", 100)],
            [("p", "q")],
            white=100,
            known_originals={"p": 60, "q": 60},
        )
        report = analyze(puzzle)
        self.assertEqual(verdicts(report), {("p", "q"): MUST_SAME})


class ConflictCoreTests(unittest.TestCase):
    def make_contradiction(self):
        # A identity, B doubles.  Overlap cell read 7 and 15: 2*7=14 != 15.
        # Extra unrelated readings must be dropped by the minimiser.
        return build(
            {"A": (ParameterChoice(1, 0),), "B": (ParameterChoice(2, 0),)},
            [
                Observation("cal", "A", 7),
                Observation("cal", "B", 15),
                Observation("unrelated1", "A", 3),
                Observation("unrelated2", "B", 8),
            ],
            [],
        )

    def test_conflict_core_is_small(self):
        report = analyze(self.make_contradiction())
        self.assertFalse(report.satisfiable)
        core = report.conflict
        self.assertIsNotNone(core)
        # A single B reading 15 is already impossible: B doubles the original
        # and 2x = 15 has no integer solution below the clamp window, so the
        # minimiser legitimately reduces the conflict to that one reading.
        self.assertEqual(core.observations, (("cal", "B", 15),))
        self.assertLessEqual(len(core.observations), 2)

    def test_conflict_core_is_irreducible(self):
        puzzle = self.make_contradiction()
        report = analyze(puzzle)
        core = report.conflict
        from exposure_judge import Observation as Obs

        remaining = [Obs(cell, group, value) for cell, group, value in core.observations]
        for drop in range(len(remaining)):
            subset = remaining[:drop] + remaining[drop + 1:]
            self.assertTrue(
                ref_subset_satisfiable(puzzle, subset, core.known_originals),
                f"core is reducible by dropping {remaining[drop]}",
            )
        for cell in core.known_originals:
            without = {c: v for c, v in core.known_originals.items() if c != cell}
            self.assertTrue(
                ref_subset_satisfiable(puzzle, remaining, without),
                f"core is reducible by dropping known original {cell!r}",
            )
        self.assertFalse(
            ref_subset_satisfiable(puzzle, remaining, core.known_originals)
        )

    def test_core_with_known_original_is_irreducible_on_both_axes(self):
        # Without the known original, 'p' could be 10.  With it pinned to 12
        # the single reading 10 cannot be explained.  The core must keep both
        # the observation and the known original, and dropping either restores
        # satisfiability.
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 10)],
            [],
            known_originals={"p": 12},
        )
        report = analyze(puzzle)
        self.assertFalse(report.satisfiable)
        core = report.conflict
        self.assertEqual(core.observations, (("p", "A", 10),))
        self.assertEqual(dict(core.known_originals), {"p": 12})
        self.assertTrue(
            ref_subset_satisfiable(
                puzzle, [Observation("p", "A", 10)], {}
            )
        )
        self.assertFalse(
            ref_subset_satisfiable(
                puzzle, [Observation("p", "A", 10)], {"p": 12}
            )
        )

    def test_conflict_core_replays_through_public_api(self):
        report = analyze(self.make_contradiction())
        core = report.conflict
        replayed = replay_conflict(core)
        self.assertFalse(replayed.satisfiable)
        # And the rebuilt request is self-contained.
        rebuilt = core.to_puzzle()
        self.assertEqual(rebuilt.black, report.conflict.black)
        self.assertFalse(analyze(rebuilt).satisfiable)

    def test_core_request_is_json_serialisable(self):
        import json

        report = analyze(self.make_contradiction())
        payload = json.dumps(report.conflict.to_request())
        self.assertIn("cal", payload)

    def test_conflicting_known_originals_survive_minimisation(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 10), Observation("p", "A", 10)][:1],
            [],
            known_originals={"p": 11},
        )
        report = analyze(puzzle)
        self.assertFalse(report.satisfiable)
        self.assertEqual(dict(report.conflict.known_originals), {"p": 11})


class BudgetTests(unittest.TestCase):
    def test_assignment_ceiling_is_enforced(self):
        groups = {
            f"G{i}": tuple(ParameterChoice(g, 0) for g in range(1, 13))
            for i in range(3)
        }
        observations = [
            Observation(f"p{i}", name, 12) for i, name in enumerate(groups)
        ]
        puzzle = build(groups, observations, [])
        with self.assertRaises(TooManyAssignments):
            Judge(puzzle, max_assignments=100).analyze()

    def test_raising_the_ceiling_allows_completion(self):
        groups = {
            "A": (ParameterChoice(1, 0),),
            "B": (ParameterChoice(1, 0), ParameterChoice(1, 1)),
        }
        puzzle = build(
            groups,
            [Observation("p", "A", 5), Observation("q", "B", 6)],
            [("p", "q")],
        )
        # Both B candidates survive, so a ceiling of 2 is needed.
        report = Judge(puzzle, max_assignments=2).analyze()
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 2)

    def test_pinning_a_group_relieves_the_ceiling(self):
        # Only one assignment survives because the known original rejects the
        # other candidate, so a ceiling of 1 is enough.
        groups = {
            "A": (ParameterChoice(1, 0),),
            "B": (ParameterChoice(1, 5), ParameterChoice(1, 6)),
        }
        puzzle = build(
            groups,
            [Observation("cal", "A", 4), Observation("cal", "B", 10)],
            [],
            known_originals={"cal": 4},
        )
        report = Judge(puzzle, max_assignments=1).analyze()
        self.assertTrue(report.satisfiable)
        self.assertEqual(len(report.assignments), 1)

    def test_negative_ceiling_rejected(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 5)],
            [],
        )
        with self.assertRaises(ValueError):
            Judge(puzzle, max_assignments=0)


class WitnessTests(unittest.TestCase):
    def test_both_witnesses_verify(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),),
             "B": (ParameterChoice(1, 0), ParameterChoice(1, 1))},
            [
                Observation("p", "A", 10),
                Observation("q", "B", 11),
            ],
            [("p", "q")],
        )
        report = analyze(puzzle)
        pair = report.pairs[0]
        self.assertEqual(pair.verdict, BOTH_POSSIBLE)
        ok, problems = verify_pair_witness(puzzle, pair, want_equal=True)
        self.assertTrue(ok, problems)
        ok, problems = verify_pair_witness(puzzle, pair, want_equal=False)
        self.assertTrue(ok, problems)

    def test_tampered_witness_is_caught(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 5), Observation("q", "A", 9)],
            [("p", "q")],
        )
        report = analyze(puzzle)
        pair = report.pairs[0]
        witness = pair.differ_witness
        # A domain-valid but wrong original must be caught by replaying the
        # readings (it would read 10 instead of 5).
        bad = dict(witness.originals)
        bad["p"] = witness.originals["q"]
        ok, problems = verify_solution(puzzle, witness.parameters, bad)
        self.assertFalse(ok)
        self.assertTrue(any("recorded 5" in problem for problem in problems))
        # Values that still replay correctly are accepted.
        ok, problems = verify_solution(
            puzzle, witness.parameters, dict(witness.originals)
        )
        self.assertTrue(ok, problems)
        # Setting both cells to the same value is also detected as not
        # differing.
        same = dict(witness.originals)
        same["p"] = same["q"]
        ok, problems = verify_solution(puzzle, witness.parameters, same)
        self.assertFalse(ok)
        self.assertTrue(any("recorded 5" in problem for problem in problems))

    def test_missing_witness_reported(self):
        puzzle = build(
            {"A": (ParameterChoice(1, 0),)},
            [Observation("p", "A", 5), Observation("q", "A", 9)],
            [("p", "q")],
        )
        report = analyze(puzzle)
        pair = report.pairs[0]
        ok, problems = verify_pair_witness(puzzle, pair, want_equal=True)
        self.assertFalse(ok)
        self.assertIn("no equal witness", problems[0])


class BruteForceDifferentialTests(unittest.TestCase):
    """Compare the solver with direct enumeration on random small requests."""

    ROUNDINGS = ("half_up", "half_down", "half_even", "floor", "ceil", "truncate")

    def random_puzzle(self, rng, trail=False):
        """Build a small request, usually from a ground truth.

        With ``trail=True`` a true parameter assignment and true originals are
        drawn first and all readings are rendered from them, so the request is
        satisfiable and corner cases (clamping, rounding, overlap cells) are
        represented.  Otherwise readings are drawn uniformly, which produces
        both satisfiable and unsatisfiable requests.
        """

        from exposure_judge.rounding import clamp, round_value

        domain_high = rng.choice([6, 8, 10])
        rounding = rng.choice(self.ROUNDINGS)
        n_groups = rng.choice([2, 2, 3])
        names = [f"G{i}" for i in range(n_groups)]
        candidate_pool = [1, 2, Fraction(1, 2), 3]
        groups = {}
        for name in names:
            count = rng.choice([1, 2, 2, 3])
            candidates = []
            used = set()
            attempts = 0
            while len(candidates) < count and attempts < 50:
                attempts += 1
                choice = ParameterChoice(
                    rng.choice(candidate_pool), rng.choice([0, 0, 1, -1, 2])
                )
                if choice.as_tuple() in used:
                    continue
                used.add(choice.as_tuple())
                candidates.append(choice)
            groups[name] = tuple(candidates)

        n_cells = rng.randint(2, 4)
        cells = [f"c{i}" for i in range(n_cells)]
        cell_readers = {}
        for cell in cells:
            count = 2 if (rng.random() < 0.45 and n_groups >= 2) else 1
            cell_readers[cell] = rng.sample(names, min(count, n_groups))
        # Make sure every group has at least one reading.
        covered = {g for readers in cell_readers.values() for g in readers}
        for name in names:
            if name in covered:
                continue
            candidates_cells = [
                cell for cell in cells if name not in cell_readers[cell]
            ]
            if not candidates_cells:
                # Every cell already reads this group; drop the group rather
                # than leaving it unconstrained.
                del groups[name]
                names.remove(name)
                continue
            cell = rng.choice(candidates_cells)
            cell_readers[cell] = cell_readers[cell] + [name]
            covered.add(name)

        truth_parameters = {
            name: rng.choice(groups[name]) for name in names
        }
        truth_originals = {
            cell: rng.randint(0, domain_high) for cell in cells
        }
        observations = []
        for cell in cells:
            for group in cell_readers[cell]:
                if trail:
                    choice = truth_parameters[group]
                    value = clamp(
                        round_value(
                            choice.apply(truth_originals[cell]), rounding
                        ),
                        0,
                        domain_high,
                    )
                else:
                    value = rng.randint(0, domain_high)
                observations.append(Observation(cell, group, value))

        known = {}
        if rng.random() < 0.4:
            cell = rng.choice(cells)
            known[cell] = (
                truth_originals[cell] if trail else rng.randint(0, domain_high)
            )

        pairs = []
        for i in range(n_cells):
            for j in range(i + 1, n_cells):
                if rng.random() < 0.6:
                    pairs.append((cells[i], cells[j]))
        return Puzzle(
            groups=groups,
            observations=observations,
            pairs=pairs,
            rounding=rounding,
            black=0,
            white=domain_high,
            known_originals=known,
            domain_low=0,
            domain_high=domain_high,
        )

    def test_random_requests_match_reference(self):
        rng = random.Random(20261201)
        checked = 0
        unsatisfiable = 0
        for _ in range(160):
            trail = rng.random() < 0.7
            puzzle = self.random_puzzle(rng, trail=trail)
            expected_assignments = ref_assignments(puzzle)
            report = analyze(puzzle)
            self.assertEqual(report.satisfiable, bool(expected_assignments),
                             msg=f"puzzle={puzzle}")
            if not report.satisfiable:
                unsatisfiable += 1
                self.assertIsNotNone(report.conflict)
                continue
            expected = ref_verdicts(puzzle)
            self.assertEqual(verdicts(report), expected, msg=f"puzzle={puzzle}")
            self.assertEqual(
                len(report.assignments), len(expected_assignments),
                msg=f"puzzle={puzzle}",
            )
            for pair in report.pairs:
                if pair.equal_possible:
                    ok, problems = verify_pair_witness(puzzle, pair, True)
                    self.assertTrue(ok, problems)
                if pair.differ_possible:
                    ok, problems = verify_pair_witness(puzzle, pair, False)
                    self.assertTrue(ok, problems)
            checked += 1
        self.assertGreater(checked, 80)
        self.assertGreaterEqual(checked + unsatisfiable, 100)

    def test_random_conflict_cores_are_irreducible(self):
        rng = random.Random(424242)
        seen = 0
        for _ in range(300):
            puzzle = self.random_puzzle(rng, trail=False)
            if ref_assignments(puzzle):
                continue
            report = analyze(puzzle)
            self.assertFalse(report.satisfiable)
            core = report.conflict
            self.assertIsNotNone(core)
            remaining = [
                Observation(cell, group, value)
                for cell, group, value in core.observations
            ]
            for drop in range(len(remaining)):
                subset = remaining[:drop] + remaining[drop + 1:]
                self.assertTrue(
                    ref_subset_satisfiable(puzzle, subset, core.known_originals),
                    msg=f"core reducible: {core.observations}",
                )
            for cell in core.known_originals:
                without = {
                    c: v for c, v in core.known_originals.items() if c != cell
                }
                self.assertTrue(
                    ref_subset_satisfiable(puzzle, remaining, without),
                    msg=f"core reducible by known original {cell!r}",
                )
            self.assertFalse(
                ref_subset_satisfiable(puzzle, remaining, core.known_originals)
            )
            seen += 1
        self.assertGreater(seen, 0)

    def test_reference_agrees_with_ground_truth(self):
        rng = random.Random(999)
        saw_satisfiable = 0
        for _ in range(80):
            puzzle = self.random_puzzle(rng, trail=True)
            self.assertTrue(ref_assignments(puzzle), msg=f"{puzzle}")
            saw_satisfiable += 1
        self.assertEqual(saw_satisfiable, 80)


if __name__ == "__main__":
    unittest.main()
