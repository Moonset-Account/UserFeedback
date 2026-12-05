"""Tests for aggregation, sum-of-squares limits and per-order contributions."""

import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cabinet_capacity import build_model, evaluate_placement, load_input  # noqa: E402
from cabinet_capacity.evaluate import PlacementError  # noqa: E402
from case_fixtures import (  # noqa: E402
    repo_root,
    standard_rotation_doc,
    triplen_neutral_doc,
)

EXAMPLE = repo_root() / "examples" / "synthetic_cabinet.json"

# The rank-optimal 4-device arrangement frozen from the verified search run.
EXAMPLE_BEST_PLACEMENT = [
    {"device_id": "D2", "sockets": ["SC2", "TB2"]},
    {"device_id": "D3", "sockets": ["SA1", "TC2"]},
    {"device_id": "D4", "sockets": ["SB1", "TA1"]},
    {"device_id": "D5", "sockets": ["SB2", "TA2"]},
]


class TestHandComputedAggregation(unittest.TestCase):
    def setUp(self):
        doc = {
            "title": "handcalc-two-cord",
            "phases": ["A", "B", "C"],
            "neutral": "N",
            "limits": {"A": 100.0, "B": 100.0, "C": 100.0, "N": 100.0},
            "rotation_matrices": standard_rotation_doc(orders=(1, 3)),
            "sockets": [
                {"id": "xA", "phase": "A", "feed": "F1"},
                {"id": "xB", "phase": "B", "feed": "F1"},
                {"id": "xC", "phase": "C", "feed": "F1"},
            ],
            "devices": [{
                "id": "L1",
                "carry_ratio": 1.0,
                "connectable_sockets": ["xA", "xB", "xC"],
                "states": {"run": {"harmonics": {
                    "1": {"mag": 10.0, "deg": 0.0},
                    "3": {"mag": 3.0, "deg": 0.0},
                }}},
            }],
            "scenarios": [{"id": "only", "failed_feeds": []}],
        }
        self.model = build_model(doc)
        self.ev = evaluate_placement(
            self.model, [{"device_id": "L1", "sockets": ["xA", "xB"]}], state_id="run"
        )
        self.case = self.ev.reports[0]

    def test_phase_a_orders_and_rms(self):
        a = self.case.conductors["A"]
        # Both cords? No: xA is one cord with normal share 0.5 of each order.
        self.assertAlmostEqual(a.orders[1].real, 5.0, places=10)
        self.assertAlmostEqual(a.orders[1].imag, 0.0, places=10)
        self.assertAlmostEqual(a.orders[3].real, 1.5, places=10)
        self.assertAlmostEqual(a.rms, math.sqrt(27.25), places=10)

    def test_phase_b_rotation_applied_per_order(self):
        b = self.case.conductors["B"]
        # h1: 0.5 * R(-120deg) * 10 = (-2.5, -5*sqrt(3)/2)
        self.assertAlmostEqual(b.orders[1].real, -2.5, places=10)
        self.assertAlmostEqual(b.orders[1].imag, -2.5 * math.sqrt(3), places=10)
        # h3 matrix is identity (3 * -120 = -360 deg).
        self.assertAlmostEqual(b.orders[3].real, 1.5, places=9)
        self.assertAlmostEqual(abs(b.orders[3].imag), 0.0, places=9)
        self.assertAlmostEqual(b.rms, math.sqrt(27.25), places=10)

    def test_neutral_same_order_phasor_superposition(self):
        n = self.case.conductors["N"]
        # h1 is the vector sum of the A cord (5+j0) and B cord
        # (-2.5 - j4.330...): magnitude 5 at -60 degrees - NOT 10 A scalar.
        self.assertAlmostEqual(n.orders[1].real, 2.5, places=10)
        self.assertAlmostEqual(n.orders[1].imag, -2.5 * math.sqrt(3), places=10)
        self.assertAlmostEqual(abs(n.orders[1]), 5.0, places=10)
        # h3 components are in phase and add scalar-like: 1.5 + 1.5 = 3.
        self.assertAlmostEqual(n.orders[3].real, 3.0, places=9)
        self.assertAlmostEqual(n.rms, math.sqrt(34.0), places=10)
        self.assertGreater(abs(n.orders[1]) + abs(n.orders[3]), n.rms)  # RMS < scalar sum

    def test_per_order_contributions_partition_sum_sq(self):
        n = self.case.conductors["N"]
        contrib = {c.order: c for c in n.order_contributions()}
        self.assertAlmostEqual(contrib[1].sum_sq, 25.0, places=10)
        self.assertAlmostEqual(contrib[3].sum_sq, 9.0, places=10)
        self.assertAlmostEqual(contrib[1].share, 25.0 / 34.0, places=10)
        self.assertAlmostEqual(contrib[3].share, 9.0 / 34.0, places=10)
        self.assertAlmostEqual(sum(c.share for c in n.order_contributions()), 1.0)
        self.assertAlmostEqual(sum(c.sum_sq for c in n.order_contributions()), n.sum_sq)


class TestTriplenNeutralBuildup(unittest.TestCase):
    PLACEMENT = [
        {"device_id": "DA", "sockets": ["a1", "a2"]},
        {"device_id": "DB", "sockets": ["b1", "b2"]},
        {"device_id": "DC", "sockets": ["c1", "c2"]},
    ]

    def _case(self, **kwargs):
        doc = triplen_neutral_doc(**kwargs)
        model = build_model(doc)
        ev = evaluate_placement(
            model, self.PLACEMENT, state_id="run", scenario_ids=["F1_lost"]
        )
        return model, ev.reports[0]

    def test_fundamentals_cancel_triplens_triple_in_neutral(self):
        _, case = self._case(neutral_limit=20.0, phase_limit=20.0)
        n = case.conductors["N"]
        # Balanced fundamental sequence sums to ~zero on neutral.
        self.assertLess(abs(n.orders[1]), 1e-9)
        # Three identical in-phase h=3 currents of 3 A survive failover at
        # carry_ratio=1.0 -> neutral h3 phasor = 9 A.
        self.assertAlmostEqual(n.orders[3].real, 9.0, places=9)
        self.assertAlmostEqual(n.orders[3].imag, 0.0, places=9)
        self.assertAlmostEqual(n.rms, 9.0, places=9)
        shares = {c.order: c.share for c in n.order_contributions()}
        self.assertAlmostEqual(shares[3], 1.0, places=12)
        # Each phase sees its own 10 A fundamental + 3 A triplen.
        for phase in ("A", "B", "C"):
            self.assertAlmostEqual(case.conductors[phase].rms, math.sqrt(109.0), places=9)

    def test_exact_limit_boundary_is_feasible(self):
        _, case_at = self._case(neutral_limit=9.0, phase_limit=math.sqrt(109.0))
        self.assertTrue(case_at.feasible)
        self.assertTrue(case_at.conductors["N"].within_limit)
        self.assertAlmostEqual(case_at.conductors["N"].utilization, 1.0, places=8)

    def test_just_over_limit_is_infeasible(self):
        _, case_over = self._case(neutral_limit=8.999, phase_limit=20.0)
        self.assertFalse(case_over.feasible)
        self.assertFalse(case_over.conductors["N"].within_limit)
        self.assertGreater(case_over.conductors["N"].utilization, 1.0)

    def test_carry_ratio_scales_surviving_input(self):
        _, case = self._case(neutral_limit=20.0, carry_ratio=0.8)
        n = case.conductors["N"]
        self.assertAlmostEqual(n.orders[3].real, 7.2, places=9)
        self.assertAlmostEqual(n.rms, 7.2, places=9)

    def test_normal_and_both_failures_consistent_for_same_phase_pairs(self):
        doc = triplen_neutral_doc(neutral_limit=9.0)
        model = build_model(doc)
        ev = evaluate_placement(model, self.PLACEMENT, state_id="run")
        self.assertEqual(len(ev.reports), 3)
        for case in ev.reports:
            self.assertAlmostEqual(case.conductors["N"].rms, 9.0, places=9)
            self.assertTrue(case.feasible)
        self.assertTrue(ev.feasible)
        self.assertIsNotNone(ev.global_bottleneck())

    def test_both_feeds_failed_devices_contribute_zero(self):
        doc = triplen_neutral_doc(neutral_limit=9.0)
        doc["scenarios"].append({"id": "both_lost", "failed_feeds": ["F1", "F2"]})
        model = build_model(doc)
        ev = evaluate_placement(model, self.PLACEMENT, state_id="run",
                                scenario_ids=["both_lost"])
        case = ev.reports[0]
        self.assertTrue(case.feasible)
        for conductor in ("A", "B", "C", "N"):
            self.assertEqual(case.conductors[conductor].rms, 0.0)
            self.assertEqual(case.conductors[conductor].sum_sq, 0.0)


class TestPlacementValidation(unittest.TestCase):
    def setUp(self):
        self.model = build_model(triplen_neutral_doc())

    def test_unknown_device(self):
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model, [{"device_id": "NOPE", "sockets": ["a1", "a2"]}])

    def test_wrong_number_of_sockets(self):
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model, [{"device_id": "DA", "sockets": ["a1"]}])

    def test_socket_not_connectable(self):
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model, [{"device_id": "DA", "sockets": ["a1", "b1"]}])

    def test_socket_double_booked(self):
        placement = [
            {"device_id": "DA", "sockets": ["a1", "a2"]},
            {"device_id": "DB", "sockets": ["b1", "a2"]},
        ]
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model, placement)

    def test_unknown_state_and_scenario(self):
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model,
                                [{"device_id": "DA", "sockets": ["a1", "a2"]}],
                                state_id="nope")
        with self.assertRaises(PlacementError):
            evaluate_placement(self.model,
                                [{"device_id": "DA", "sockets": ["a1", "a2"]}],
                                scenario_ids=["nope"])


class TestShippedBestPlacementEvaluatesFeasible(unittest.TestCase):
    def test_frozen_optimum_passes_all_cases(self):
        model = build_model(load_input(EXAMPLE))
        ev = evaluate_placement(model, EXAMPLE_BEST_PLACEMENT)
        self.assertEqual(len(ev.reports), 3 * 2)  # 3 scenarios x 2 states
        self.assertTrue(ev.feasible)
        bottleneck = ev.global_bottleneck()
        self.assertIsNotNone(bottleneck)
        case, conductor = bottleneck
        self.assertEqual((case.scenario_id, case.state_id, conductor.conductor),
                         ("feed_F1_lost", "peak", "N"))
        self.assertAlmostEqual(conductor.rms, 5.326474, delta=1e-4)
        self.assertAlmostEqual(conductor.limit, 6.0)
        # Per-order contributions at the bottleneck: h=3 is the dominant order.
        by_order = {c.order: c for c in conductor.order_contributions()}
        self.assertGreater(by_order[3].share, 0.7)
        self.assertAlmostEqual(sum(c.share for c in conductor.order_contributions()), 1.0)
        # The F1/F2 loss cases are phase-mirrored and share the same neutral.
        n_f1 = next(c for c in ev.reports if c.scenario_id == "feed_F1_lost"
                    and c.state_id == "peak").conductors["N"].rms
        n_f2 = next(c for c in ev.reports if c.scenario_id == "feed_F2_lost"
                    and c.state_id == "peak").conductors["N"].rms
        self.assertAlmostEqual(n_f1, n_f2, places=12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
