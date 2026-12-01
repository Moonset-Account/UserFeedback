"""The task's explicit acceptance cross-check.

"用单格的边缘分布全相同、共用置换后整卡却有差异的印刷规则核对。"

We verify end-to-end that the reviewer:

* accepts the per-cell-independent twin as indistinguishable;
* rejects the batch-shared rule at the WHOLE-CARD level for both custodians;
* reports a concrete observation with exact probabilities on both sides;
* independently confirms every single-cell marginal is identical (1/2);
* works from the shipped JSON request examples.
"""

import json
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.distribution import build_card_distribution, position_marginals
from card_reviewer.io import load_request, mandated_leak_rule, run_request
from card_reviewer.model import ComparisonItem, GenerationRule, PixelRule
from card_reviewer.review import review_rule

EXAMPLES = ROOT / "examples"


class TestMandatedSharedPermutationCrossCheck(unittest.TestCase):
    def setUp(self):
        self.rule = mandated_leak_rule()
        self.x = (0, 0)
        self.y = (0, 1)

    def test_review_flags_whole_card_difference_with_witness(self):
        report = review_rule(
            self.rule,
            [ComparisonItem(self.x, self.y, name="00-vs-01")],
            check_reconstruction=False,
        )
        self.assertFalse(report.security_ok)
        item = report.items[0]
        self.assertFalse(item.equal)
        for custodian in ("A", "B"):
            result = item.results[custodian]
            self.assertFalse(result.equal, msg=f"custodian {custodian} must detect the leak")
            self.assertEqual(result.difference_count, 4)
            witness = result.witness
            self.assertIsNotNone(witness)
            # Witness probabilities must agree with the raw exact distributions.
            dx = build_card_distribution(self.rule, self.x, custodian)
            dy = build_card_distribution(self.rule, self.y, custodian)
            self.assertEqual(witness.probability_x, dx.get(witness.observation, F(0)))
            self.assertEqual(witness.probability_y, dy.get(witness.observation, F(0)))
            self.assertEqual(
                witness.delta, witness.probability_x - witness.probability_y
            )

    def test_deterministic_witness_value_and_exact_probabilities(self):
        report = review_rule(
            self.rule, [ComparisonItem(self.x, self.y)], check_reconstruction=False
        )
        res_a = report.items[0].results["A"]
        # Max-gap tie is broken by lexicographically smallest observation:
        # (0,1,0,1) is the smallest of the four differing observations.
        self.assertEqual(res_a.witness.observation, (0, 1, 0, 1))
        self.assertEqual(res_a.witness.probability_x, F(1, 2))
        self.assertEqual(res_a.witness.probability_y, F(0, 1))

        # The canonical "both pixels print the same orientation" observation
        # is present with 1/2 under pattern 00 and 0 under pattern 01.
        canonical = (1, 0, 1, 0)
        entries = {d.observation: d for d in res_a.differences}
        self.assertIn(canonical, entries)
        self.assertEqual(entries[canonical].probability_x, F(1, 2))
        self.assertEqual(entries[canonical].probability_y, F(0))

    def test_all_single_cell_marginals_identical_across_patterns(self):
        """Independent recomputation of the 'edge distributions' the task names."""
        for custodian in ("A", "B"):
            mx = position_marginals(
                build_card_distribution(self.rule, self.x, custodian), 4
            )
            my = position_marginals(
                build_card_distribution(self.rule, self.y, custodian), 4
            )
            self.assertEqual(mx, my)
            self.assertEqual(mx, [F(1, 2)] * 4)

    def test_same_tables_with_independent_per_cell_permutation_pass(self):
        twin = GenerationRule(
            pixel_rules=self.rule.pixel_rules,
            width=2,
            permutation_mode="independent",
            permutations=[[0, 1], [1, 0]],
            permutation_weights=["1/2", "1/2"],
            name="mandated-rule-independent-twin",
        )
        report = review_rule(
            twin, [ComparisonItem(self.x, self.y)], check_reconstruction=False
        )
        self.assertTrue(report.security_ok)
        self.assertTrue(report.items[0].equal)
        for custodian, result in report.items[0].results.items():
            self.assertTrue(result.equal, msg=custodian)
            self.assertIsNone(result.witness)

    def test_shipped_json_mandated_request(self):
        request = load_request(EXAMPLES / "mandated_leak_request.json")
        self.assertEqual(request.rule.permutation_mode, "shared")
        report = run_request(EXAMPLES / "mandated_leak_request.json")
        self.assertFalse(report.accepted)
        self.assertFalse(report.security_ok)
        payload = report.to_dict()
        # The JSON-serialised witness carries exact numerator/denominator.
        witness = payload["items"][0]["custodians"]["A"]["witness"]
        self.assertEqual(witness["observation_bits"], [0, 1, 0, 1])
        self.assertEqual(witness["probability_x"], {"numerator": 1, "denominator": 2})
        self.assertEqual(witness["probability_y"], {"numerator": 0, "denominator": 1})
        json.dumps(payload, ensure_ascii=False)  # must be fully serialisable

    def test_shipped_shared_vcs_request_reconstructs_but_leaks_on_card_b(self):
        report = run_request(EXAMPLES / "shared_perm_vcs_request.json")
        # Zero-offset threshold read-back succeeds for both target patterns...
        self.assertIsNotNone(report.reconstruction)
        self.assertTrue(report.reconstruction.ok)
        # ...but the shared permutation makes custodian B's whole card differ.
        item = report.items[0]
        self.assertTrue(item.results["A"].equal)
        self.assertFalse(item.results["B"].equal)
        self.assertFalse(report.accepted)


class TestCustomLeakConstruction(unittest.TestCase):
    """A second, independently hand-built marginal-equal/joint-diff rule
    with non-uniform candidate weights (1/3, 2/3) to exercise exact weights
    in the witness path."""

    def test_weighted_shared_correlation_witness(self):
        rule = GenerationRule(
            name="weighted-shared-leak",
            width=2,
            permutation_mode="shared",
            permutations=[[0, 1], [1, 0]],
            permutation_weights=["1/2", "1/2"],
            pixel_rules=[
                PixelRule(
                    {
                        0: [
                            {"weight": "1/3", "card_a": [1, 0], "card_b": [1, 0]},
                            {"weight": "2/3", "card_a": [0, 1], "card_b": [0, 1]},
                        ],
                        1: [
                            {"weight": "1/3", "card_a": [1, 0], "card_b": [1, 0]},
                            {"weight": "2/3", "card_a": [0, 1], "card_b": [0, 1]},
                        ],
                    }
                ),
                PixelRule(
                    {
                        0: [
                            {"weight": "1/3", "card_a": [1, 0], "card_b": [1, 0]},
                            {"weight": "2/3", "card_a": [0, 1], "card_b": [0, 1]},
                        ],
                        1: [
                            {"weight": "2/3", "card_a": [1, 0], "card_b": [0, 1]},
                            {"weight": "1/3", "card_a": [0, 1], "card_b": [1, 0]},
                        ],
                    }
                ),
            ],
        )
        report = review_rule(
            rule, [ComparisonItem((0, 0), (0, 1))], check_reconstruction=False
        )
        res = report.items[0].results["A"]
        # Exact hand calculation for observation (0,1,0,1) (both blocks are
        # the (0,1) orientation):
        #   pi=id   : needs both candidate orientations (0,1);
        #   pi=swap : needs both candidate orientations (1,0).
        # Pattern X=(0,0) uses the 1/3-vs-2/3 table at both pixels -> 5/18;
        # pattern Y=(0,1) flips pixel 1's weights -> 2/9.
        self.assertFalse(res.equal)
        self.assertEqual(res.difference_count, 4)
        w = res.witness
        self.assertEqual(w.observation, (0, 1, 0, 1))
        self.assertEqual(w.probability_x, F(5, 18))
        self.assertEqual(w.probability_y, F(2, 9))
        self.assertEqual(w.delta, F(1, 18))
        # Witness probabilities must agree with the raw distribution maps.
        self.assertEqual(
            w.probability_x,
            build_card_distribution(rule, (0, 0), "A").get(w.observation, F(0)),
        )
        self.assertEqual(
            w.probability_y,
            build_card_distribution(rule, (0, 1), "A").get(w.observation, F(0)),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
