"""Tests for the exact arrangement search and its optimality guarantees."""

import itertools
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cabinet_capacity import build_model, evaluate_placement, find_best_arrangement, load_input  # noqa: E402
from cabinet_capacity.search import build_options  # noqa: E402
from case_fixtures import (  # noqa: E402
    repo_root,
    tiny_oracle_doc,
    two_device_boundary_doc,
    triplen_neutral_doc,
)

EXAMPLE = repo_root() / "examples" / "synthetic_cabinet.json"
EXAMPLE_BEST_PLACEMENT = [
    {"device_id": "D2", "sockets": ["SC2", "TB2"]},
    {"device_id": "D3", "sockets": ["SA1", "TC2"]},
    {"device_id": "D4", "sockets": ["SB1", "TA1"]},
    {"device_id": "D5", "sockets": ["SB2", "TA2"]},
]


def canonical(placement):
    return sorted((p["device_id"], tuple(sorted(p["sockets"]))) for p in placement)


def brute_force_oracle(doc):
    """Independent enumeration: every skip/option combination + evaluator."""
    model = build_model(doc)
    options = build_options(model, require_cross_feed=True)
    device_ids = list(model.devices.keys())
    choices = [[None] + options[did] for did in device_ids]

    best_k = -1
    best_util = None
    best_placement = None
    for combo in itertools.product(*choices):
        used: set[str] = set()
        placement = []
        for did, option in zip(device_ids, combo):
            if option is None:
                continue
            if any(sid in used for sid in option.sockets):
                break
            used.update(option.sockets)
            placement.append({"device_id": did, "sockets": list(option.sockets)})
        else:
            ev = evaluate_placement(model, placement)
            if not ev.feasible:
                continue
            worst = max((case.bottleneck[1] or 0.0) for case in ev.reports)
            k = len(placement)
            if (k > best_k or
                    (k == best_k and (best_util is None or worst < best_util - 1e-12))):
                best_k, best_util, best_placement = k, worst, placement
    return best_k, best_util, best_placement


class TestShippedExampleSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = load_input(EXAMPLE)
        cls.result = find_best_arrangement(cls.doc)

    def test_finds_four_of_five_and_frozen_arrangement(self):
        r = self.result
        self.assertFalse(r.truncated)
        self.assertTrue(r.to_dict()["search"]["exact"])
        self.assertEqual(r.max_devices, 4)
        self.assertEqual(r.device_count_total, 5)
        self.assertEqual(r.optimal_count, 12)
        self.assertEqual([(p["device_id"], p["sockets"]) for p in r.best.placement],
                         [(p["device_id"], p["sockets"]) for p in EXAMPLE_BEST_PLACEMENT])

    def test_bottleneck_values_verified(self):
        bn = self.result.best.bottleneck_ref
        self.assertEqual((bn["scenario_id"], bn["state_id"], bn["conductor"]),
                         ("feed_F1_lost", "peak", "N"))
        self.assertAlmostEqual(bn["rms"], 5.326474, delta=2e-4)
        self.assertAlmostEqual(bn["utilization"], 0.887746, delta=2e-4)
        # Per-order table reconstructs the reported RMS.
        sq = sum(c["sum_sq"] for c in bn["order_contributions"])
        self.assertAlmostEqual(sq, bn["sum_sq"], places=9)
        self.assertAlmostEqual((sq ** 0.5), bn["rms"], places=9)

    def test_best_placement_passes_public_evaluator(self):
        ev = evaluate_placement(build_model(self.doc), self.result.best.placement)
        self.assertTrue(ev.feasible)

    def test_peak_pin_matches_worst_case(self):
        pinned = find_best_arrangement(self.doc, state_id="peak")
        self.assertEqual(pinned.max_devices, 4)
        self.assertEqual(canonical(pinned.best.placement),
                         canonical(self.result.best.placement))

    def test_idle_state_allows_all_five(self):
        idle = find_best_arrangement(self.doc, state_id="idle")
        self.assertEqual(idle.max_devices, 5)
        self.assertFalse(idle.truncated)
        ev = evaluate_placement(build_model(self.doc), idle.best.placement, state_id="idle")
        self.assertTrue(ev.feasible)

    def test_invalid_state_raises(self):
        with self.assertRaises(ValueError):
            find_best_arrangement(self.doc, state_id="sleep")

    def test_deterministic_and_json_serializable(self):
        again = find_best_arrangement(self.doc)
        payload1 = json.dumps(self.result.to_dict(), sort_keys=True, allow_nan=False)
        payload2 = json.dumps(again.to_dict(), sort_keys=True, allow_nan=False)
        self.assertEqual(payload1, payload2)


class TestBoundaryCardinality(unittest.TestCase):
    def test_exact_limit_allows_both_devices(self):
        doc = two_device_boundary_doc(phase_limit=12.0)
        r = find_best_arrangement(doc)
        self.assertEqual(r.max_devices, 2)
        self.assertFalse(r.truncated)
        ev = evaluate_placement(build_model(doc), r.best.placement)
        self.assertTrue(ev.feasible)
        # At least one phase sits exactly at the 12 A boundary in a failover case.
        utils = [case.bottleneck[1] for case in ev.reports]
        self.assertAlmostEqual(max(utils), 1.0, delta=1e-6)

    def test_just_below_single_device_failover_limit_yields_zero(self):
        # carry_ratio=1.0 means a feed-loss survivor injects the full 12 A
        # spectrum on one phase; a 11.99 A limit therefore rejects even one
        # device because every listed combination includes a feed loss.
        doc = two_device_boundary_doc(phase_limit=11.99)
        r = find_best_arrangement(doc)
        self.assertEqual(r.max_devices, 0)
        k, _, _ = brute_force_oracle(doc)
        self.assertEqual(k, 0)

    def test_carry_ratio_controls_single_device_failover_boundary(self):
        # Phase limit 11 A.  With carry_ratio=1.0 a single mixed-phase device
        # is fine in normal sharing (two 6 A cords) but its feed-loss
        # survivor injects the full 12 A -> rejected in every combo.
        doc_full = two_device_boundary_doc(phase_limit=11.0)
        self.assertEqual(find_best_arrangement(doc_full).max_devices, 0)

        # Reducing the failover take-over fraction to 0.9 drops the surviving
        # input to 10.8 A, so exactly one device becomes feasible; two devices
        # still overload a phase in normal sharing (four 6 A cords over three
        # phases force a 12 A aligned sum on some phase).
        doc_carry = two_device_boundary_doc(phase_limit=11.0)
        for device in doc_carry["devices"]:
            device["carry_ratio"] = 0.9
        r = find_best_arrangement(doc_carry)
        self.assertEqual(r.max_devices, 1)
        ev = evaluate_placement(build_model(doc_carry), r.best.placement)
        self.assertTrue(ev.feasible)
        worst = max(case.bottleneck[1] or 0.0 for case in ev.reports)
        self.assertLessEqual(worst, 1.0 + 1e-9)

    def test_neutral_boundary_cliff(self):
        doc = triplen_neutral_doc(neutral_limit=9.0, phase_limit=20.0)
        r = find_best_arrangement(doc)
        # Three devices together give N h1 cancellation + 9 A triplen, exactly
        # at the 9 A neutral limit -> all three fit at the boundary.
        self.assertEqual(r.max_devices, 3)
        # At 8 A even one same-phase-paired device draws sqrt(10^2+3^2)=10.44 A
        # through the neutral, so the exact optimum is the empty arrangement.
        tight = triplen_neutral_doc(neutral_limit=8.0, phase_limit=20.0)
        r2 = find_best_arrangement(tight)
        self.assertEqual(r2.max_devices, 0)
        k, _, _ = brute_force_oracle(tight)
        self.assertEqual(k, 0)


class TestOracleOptimality(unittest.TestCase):
    def test_search_matches_independent_enumeration(self):
        doc = tiny_oracle_doc()
        result = find_best_arrangement(doc, max_results=5)
        oracle_k, oracle_util, oracle_placement = brute_force_oracle(doc)

        self.assertEqual(result.max_devices, oracle_k)
        self.assertIsNotNone(result.best)
        # The search winner achieves the oracle's best worst-case utilisation.
        self.assertAlmostEqual(result.best.worst_util, oracle_util, delta=1e-9)

        # And its placement is genuinely feasible under the public evaluator.
        ev = evaluate_placement(build_model(doc), result.best.placement)
        self.assertTrue(ev.feasible)

        # The oracle optimum itself must be a placement the search could rank.
        self.assertIsNotNone(oracle_placement)
        self.assertEqual(len(oracle_placement), oracle_k)

    def test_oracle_on_boundary_fixture(self):
        doc = two_device_boundary_doc(phase_limit=12.0)
        k, util, placement = brute_force_oracle(doc)
        self.assertEqual(k, 2)
        self.assertAlmostEqual(util, 1.0, delta=1e-9)
        self.assertEqual(len(placement), 2)


class TestSearchGuardsAndOptions(unittest.TestCase):
    def test_node_limit_marks_truncation(self):
        doc = two_device_boundary_doc()
        result = find_best_arrangement(doc, node_limit=1)
        self.assertTrue(result.truncated)
        self.assertFalse(result.to_dict()["search"]["exact"])

    def test_cross_feed_filter(self):
        model = build_model(load_input(EXAMPLE))
        cross = build_options(model, require_cross_feed=True)
        any_pair = build_options(model, require_cross_feed=False)
        # D1 has 3 F1 + 3 F2 qualified sockets: 9 cross pairs vs 15 total.
        self.assertEqual(len(cross["D1"]), 9)
        self.assertEqual(len(any_pair["D1"]), 15)
        # D5 has 4 + 4 qualified sockets: 16 cross vs 28 total.
        self.assertEqual(len(cross["D5"]), 16)
        self.assertEqual(len(any_pair["D5"]), 28)
        for did in model.devices:
            self.assertLessEqual(len(cross[did]), len(any_pair[did]))

    def test_same_feed_allowed_search_runs(self):
        doc = two_device_boundary_doc()
        result = find_best_arrangement(doc, require_cross_feed=False)
        self.assertFalse(result.truncated)
        self.assertEqual(result.max_devices, 2)

    def test_bad_max_results_rejected(self):
        with self.assertRaises(ValueError):
            find_best_arrangement(two_device_boundary_doc(), max_results=0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
