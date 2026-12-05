"""Tests for input parsing, validation and the shipped synthetic example."""

import copy
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cabinet_capacity import ModelError, PhasorError, build_model, load_input  # noqa: E402
from case_fixtures import repo_root, triplen_neutral_doc  # noqa: E402

EXAMPLE_PATH = repo_root() / "examples" / "synthetic_cabinet.json"


class TestShippedExampleDocument(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = load_input(EXAMPLE_PATH)
        cls.model = build_model(cls.doc)

    def test_example_structure(self):
        self.assertEqual(self.model.title, "small-cabinet-synthetic-01")
        self.assertEqual(self.model.phases, ("A", "B", "C"))
        self.assertEqual(self.model.neutral, "N")
        self.assertEqual(len(self.model.sockets), 12)
        self.assertEqual(len(self.model.devices), 5)
        self.assertEqual([s.id for s in self.model.scenarios],
                         ["normal", "feed_F1_lost", "feed_F2_lost"])
        self.assertEqual(self.model.state_ids, ("peak", "idle"))
        self.assertTrue(self.model.require_cross_feed)
        self.assertEqual(self.model.feed_ids(), ("F1", "F2"))

    def test_example_matrices_cover_all_orders(self):
        orders = {1, 3, 5, 9}
        for device in self.model.devices.values():
            for state in device.states.values():
                self.assertEqual(set(state.harmonics), orders)
                for phase in self.model.phases:
                    for h in orders:
                        # Must not raise.
                        self.model.rotations.matrix_for(phase, h)

    def test_example_json_is_valid_and_self_contained(self):
        # The file on disk is plain JSON with embedded matrices (no code gen
        # required at evaluation time).
        raw = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
        self.assertIn("rotation_matrices", raw)
        self.assertEqual(set(raw["rotation_matrices"]), {"A", "B", "C"})


class TestValidation(unittest.TestCase):
    def _base_doc(self):
        return triplen_neutral_doc()

    def test_valid_fixture_builds(self):
        model = build_model(self._base_doc())
        self.assertEqual(len(model.sockets), 6)
        self.assertEqual(len(model.devices), 3)

    def test_unknown_socket_phase(self):
        doc = self._base_doc()
        doc["sockets"][0]["phase"] = "D"
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_unknown_connectable_socket(self):
        doc = self._base_doc()
        doc["devices"][0]["connectable_sockets"] = ["a1", "zzz"]
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_duplicate_socket_id(self):
        doc = self._base_doc()
        doc["sockets"][1]["id"] = "a1"
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_device_needs_two_sockets(self):
        doc = self._base_doc()
        doc["devices"][0]["connectable_sockets"] = ["a1"]
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_duplicate_device_id(self):
        doc = self._base_doc()
        doc["devices"][1]["id"] = "DA"
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_bad_limit(self):
        doc = self._base_doc()
        doc["limits"]["N"] = -1
        with self.assertRaises(ModelError):
            build_model(doc)
        doc = self._base_doc()
        doc["limits"]["N"] = "lots"
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_limit_key_for_unknown_conductor(self):
        doc = self._base_doc()
        doc["limits"]["D"] = 10.0
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_scenario_unknown_feed(self):
        doc = self._base_doc()
        doc["scenarios"].append({"id": "bogus", "failed_feeds": ["F9"]})
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_bad_harmonic_phasor(self):
        doc = self._base_doc()
        doc["devices"][0]["states"]["run"]["harmonics"]["3"] = {"mag": -2}
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_empty_harmonics_rejected(self):
        doc = self._base_doc()
        doc["devices"][0]["states"]["run"]["harmonics"] = {}
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_bad_rotation_matrix_shape(self):
        doc = self._base_doc()
        doc["rotation_matrices"]["A"]["1"] = [[1, 0]]
        with self.assertRaises(ModelError):
            build_model(doc)

    def test_missing_rotation_for_used_order_raises_at_eval(self):
        doc = self._base_doc()
        # Remove the per-order B table entry for order 3 -> B has only an h=1
        # entry and no flat fallback, so evaluating a B-phase cord must fail.
        del doc["rotation_matrices"]["B"]["3"]
        model = build_model(doc)
        from cabinet_capacity import evaluate_placement
        placement = [{"device_id": "DB", "sockets": ["b1", "b2"]}]
        with self.assertRaises(PhasorError):
            evaluate_placement(model, placement)

    def test_load_input_missing_file(self):
        with self.assertRaises(ModelError):
            load_input(repo_root() / "does_not_exist.json")

    def test_states_as_list_form(self):
        doc = self._base_doc()
        device = copy.deepcopy(doc["devices"][0])
        device["states"] = [{"id": "run", "harmonics": device["states"]["run"]["harmonics"]}]
        doc["devices"][0] = device
        model = build_model(doc)
        self.assertIn("run", model.devices["DA"].states)

    def test_angle_shorthand_builds_per_order_matrices(self):
        doc = self._base_doc()
        del doc["rotation_matrices"]
        doc["phase_angles_deg"] = {"A": 0.0, "B": -120.0, "C": 120.0}
        model = build_model(doc)
        from cabinet_capacity import evaluate_placement
        placement = [
            {"device_id": "DA", "sockets": ["a1", "a2"]},
            {"device_id": "DB", "sockets": ["b1", "b2"]},
            {"device_id": "DC", "sockets": ["c1", "c2"]},
        ]
        ev = evaluate_placement(model, placement, state_id="run", scenario_ids=["F1_lost"])
        n = ev.reports[0].conductors["N"]
        self.assertLess(abs(n.orders[1]), 1e-9)
        self.assertAlmostEqual(n.orders[3].real, 9.0, places=9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
