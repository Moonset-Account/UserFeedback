"""Boundary cases from the task statement: N<=6 domain, m=1 expansion,
missing offsets for the reconstruction check, and CLI error handling."""

import contextlib
import io
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.errors import RequestValidationError, RuleValidationError
from card_reviewer.io import main, request_from_dict
from card_reviewer.model import GenerationRule, PixelRule
from card_reviewer.distribution import build_card_distribution


def _m1_pixel():
    return PixelRule(
        {
            0: [{"weight": 1, "card_a": [0], "card_b": [0]}],
            1: [{"weight": 1, "card_a": [1], "card_b": [1]}],
        }
    )


class TestDomainBoundaries(unittest.TestCase):
    def test_at_most_six_pixels_enforced(self):
        rules = [_m1_pixel() for _ in range(7)]
        with self.assertRaises(RuleValidationError) as ctx:
            GenerationRule(rules, width=7)
        self.assertIn("at most 6", str(ctx.exception))

    def test_six_pixels_allowed(self):
        rules = [_m1_pixel() for _ in range(6)]
        rule = GenerationRule(rules, width=3)
        self.assertEqual(rule.n_pixels, 6)
        self.assertEqual(rule.height, 2)

    def test_microcell_expansion_one_defaults_to_identity_permutation(self):
        rule = GenerationRule([_m1_pixel(), _m1_pixel()], width=2)
        self.assertEqual(rule.microcells, 1)
        self.assertEqual(rule.permutations, ((0,),))
        self.assertEqual(rule.permutation_weights, (F(1),))
        d0 = build_card_distribution(rule, (0, 1), "A")
        # No permutation randomness with m=1: card A is exactly the colour bits.
        self.assertEqual(d0, {(0, 1): F(1)})

    def test_reconstruction_requires_offsets(self):
        data = {
            "rule": {"pixel_rules": [{"tables": {
                "0": [{"weight": 1, "card_a": [1, 0], "card_b": [1, 0]}],
                "1": [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
            }}]},
            "comparisons": [{"x": "0", "y": "1"}],
            # no "offsets" and check_reconstruction defaults to true
        }
        with self.assertRaises(RequestValidationError):
            request_from_dict(data)

    def test_distribution_only_request_without_offsets_is_valid(self):
        data = {
            "rule": {"pixel_rules": [{"tables": {
                "0": [{"weight": 1, "card_a": [1, 0], "card_b": [1, 0]}],
                "1": [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
            }}]},
            "comparisons": [{"x": "0", "y": "1"}],
            "check_reconstruction": False,
        }
        request = request_from_dict(data)
        self.assertFalse(request.check_reconstruction)

    def test_cli_missing_request_returns_error_status(self):
        buf = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = main(["review", str(ROOT / "examples" / "missing_request.json")])
        self.assertEqual(rc, 1)
        self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
