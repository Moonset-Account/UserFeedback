"""Tests for the request data model and JSON loading."""

import json
import unittest
from fractions import Fraction

from exposure_judge import (
    ExposureModelError,
    Observation,
    ParameterChoice,
    Puzzle,
    candidate_grid,
    puzzle_from_dict,
)
from exposure_judge.loading import parse_number


def simple_puzzle(**overrides):
    base = dict(
        groups={
            "A": (ParameterChoice(1, 0),),
            "B": (ParameterChoice(2, 0),),
        },
        observations=[
            Observation("p", "A", 5),
            Observation("q", "B", 10),
        ],
        pairs=[("p", "q")],
    )
    base.update(overrides)
    return Puzzle(**base)


class ParameterChoiceTests(unittest.TestCase):
    def test_ints_become_exact_fractions(self):
        choice = ParameterChoice(3, -7)
        self.assertEqual(choice.gain, Fraction(3))
        self.assertEqual(choice.bias, Fraction(-7))
        self.assertEqual(choice.apply(10), Fraction(23))

    def test_fractional_gain_is_exact(self):
        choice = ParameterChoice("1/3", 0)
        self.assertEqual(choice.gain, Fraction(1, 3))
        self.assertEqual(choice.apply(9), Fraction(3))

    def test_float_is_read_as_its_decimal_text(self):
        choice = ParameterChoice(0.1, 0.25)
        self.assertEqual(choice.gain, Fraction(1, 10))
        self.assertEqual(choice.bias, Fraction(1, 4))

    def test_non_finite_float_rejected(self):
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ExposureModelError):
                ParameterChoice(bad, 0)

    def test_bool_rejected(self):
        with self.assertRaises(ExposureModelError):
            ParameterChoice(True, 0)

    def test_equality_is_exact(self):
        self.assertEqual(ParameterChoice(1, 0), ParameterChoice(Fraction(2, 2), 0))


class ObservationTests(unittest.TestCase):
    def test_non_integer_value_rejected(self):
        for bad in (1.0, "7", None, True):
            with self.assertRaises(ExposureModelError):
                Observation("p", "A", bad)

    def test_empty_names_rejected(self):
        with self.assertRaises(ExposureModelError):
            Observation("", "A", 1)
        with self.assertRaises(ExposureModelError):
            Observation("p", "", 1)


class PuzzleValidationTests(unittest.TestCase):
    def test_unknown_group_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(observations=[Observation("p", "Z", 5)])

    def test_duplicate_reading_same_group_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(
                observations=[
                    Observation("p", "A", 5),
                    Observation("p", "A", 6),
                ],
                pairs=[],
            )

    def test_duplicate_candidate_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(
                groups={
                    "A": (ParameterChoice(1, 0), ParameterChoice(1, 0)),
                    "B": (ParameterChoice(2, 0),),
                }
            )

    def test_empty_candidate_list_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(groups={"A": (), "B": (ParameterChoice(2, 0),)})

    def test_reading_outside_clamp_window_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(white=8)

    def test_black_above_white_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(black=50, white=10)

    def test_known_original_outside_domain_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(known_originals={"p": 5000})

    def test_known_original_for_unobserved_cell_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(known_originals={"ghost": 10})

    def test_pair_with_unobserved_cell_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(pairs=[("p", "ghost")])

    def test_self_pair_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(pairs=[("p", "p")])

    def test_group_without_readings_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(
                groups={
                    "A": (ParameterChoice(1, 0),),
                    "B": (ParameterChoice(2, 0),),
                    "unused": (ParameterChoice(1, 0),),
                }
            )

    def test_unknown_rounding_rule_rejected(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(rounding="nearest")

    def test_domain_ordering(self):
        with self.assertRaises(ExposureModelError):
            simple_puzzle(domain_low=4095, domain_high=0)

    def test_valid_puzzle_keeps_observations(self):
        puzzle = simple_puzzle()
        self.assertEqual(puzzle.cells(), ["p", "q"])
        self.assertEqual(puzzle.readings_of("p"), {"A": 5})


class LoadingTests(unittest.TestCase):
    def test_candidate_grid_cross_product(self):
        grid = candidate_grid([1, 2], [0, 5])
        self.assertEqual(grid, (
            ParameterChoice(1, 0),
            ParameterChoice(1, 5),
            ParameterChoice(2, 0),
            ParameterChoice(2, 5),
        ))

    def test_parse_number_variants(self):
        self.assertEqual(parse_number(3), 3)
        self.assertEqual(parse_number("3"), 3)
        self.assertEqual(parse_number("3/4"), Fraction(3, 4))
        self.assertEqual(parse_number(0.1), Fraction(1, 10))

    def test_parse_number_rejects_garbage(self):
        for bad in ("x/2", "1/0", "z", None, [1]):
            with self.assertRaises(ExposureModelError):
                parse_number(bad)

    def test_parse_number_rejects_non_finite_floats(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ExposureModelError):
                parse_number(bad)

    def test_puzzle_from_dict_full_shape(self):
        data = {
            "groups": {
                "left": {"candidates": [[1, 0], [1, -1]]},
                "right": {"gains": [2], "biases": [0]},
            },
            "observations": [
                {"cell": "p", "group": "left", "value": 100},
                {"cell": "q", "group": "right", "value": 200},
                {"cell": "p", "group": "right", "value": 101},
            ],
            "known_originals": {},
            "pairs": [["p", "q"]],
            "rounding": "half_up",
            "black": 16,
            "white": 4080,
            "original_domain": [0, 4095],
        }
        puzzle = puzzle_from_dict(data)
        self.assertEqual(puzzle.groups["left"],
                         (ParameterChoice(1, 0), ParameterChoice(1, -1)))
        self.assertEqual(puzzle.groups["right"], (ParameterChoice(2, 0),))
        self.assertEqual(puzzle.black, 16)
        self.assertEqual(puzzle.white, 4080)
        self.assertEqual(puzzle.pairs, [("p", "q")])

    def test_puzzle_from_dict_rational_strings(self):
        data = {
            "groups": {"g": {"candidates": [["1/2", 0]]}},
            "observations": [{"cell": "p", "group": "g", "value": 3}],
            "pairs": [],
        }
        puzzle = puzzle_from_dict(data)
        self.assertEqual(puzzle.groups["g"][0].gain, Fraction(1, 2))

    def test_puzzle_from_dict_missing_gain(self):
        with self.assertRaises(ExposureModelError):
            puzzle_from_dict({
                "groups": {"g": {"candidates": [{"bias": 0}]}},
                "observations": [],
            })

    def test_puzzle_from_dict_bad_observation(self):
        with self.assertRaises(ExposureModelError):
            puzzle_from_dict({
                "groups": {"g": {"candidates": [[1, 0]]}},
                "observations": [{"cell": "p", "value": 3}],
            })

    def test_puzzle_from_dict_not_an_object(self):
        with self.assertRaises(ExposureModelError):
            puzzle_from_dict([])

    def test_puzzle_from_dict_rejects_float_values(self):
        base = {
            "groups": {"g": {"candidates": [[1, 0]]}},
            "observations": [{"cell": "p", "group": "g", "value": 3}],
            "pairs": [],
        }
        for field in ("value",):
            broken = json.loads(json.dumps(base))
            broken["observations"][0][field] = 3.0
            with self.assertRaises(ExposureModelError):
                puzzle_from_dict(broken)

    def test_puzzle_from_dict_rejects_float_thresholds(self):
        base = {
            "groups": {"g": {"candidates": [[1, 0]]}},
            "observations": [{"cell": "p", "group": "g", "value": 3}],
            "pairs": [],
        }
        for key in ("black", "white"):
            broken = dict(base)
            broken[key] = 0.0
            with self.assertRaises(ExposureModelError):
                puzzle_from_dict(broken)

    def test_puzzle_from_dict_rejects_float_known_original(self):
        base = {
            "groups": {"g": {"candidates": [[1, 0]]}},
            "observations": [{"cell": "p", "group": "g", "value": 3}],
            "known_originals": {"p": 3.0},
            "pairs": [],
        }
        with self.assertRaises(ExposureModelError):
            puzzle_from_dict(base)


if __name__ == "__main__":
    unittest.main()
