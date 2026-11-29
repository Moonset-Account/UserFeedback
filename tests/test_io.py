"""Loading a scenario from plain data and round-tripping it."""

import json
import os
import tempfile
import unittest

from evidence_recon import (
    check, evaluate_event, scenario_from_dict, scenario_to_dict,
)

HERE = os.path.dirname(os.path.abspath(__file__))

# A small but complete record file: one box, two items, a clean excursion.
RECORDS = {
    "scales": [
        {"scale_id": "S1", "bias_bounds": [[0, 0]], "precision": 1},
    ],
    "tares": [
        {"tare_id": "T1", "box_id": "BOX1", "mass": 100},
    ],
    "known_item_masses": [
        {"item_id": "B", "mass": 40},
    ],
    "chains": [
        {
            "box_id": "BOX1",
            "seal_id": "SEAL-17",
            "initial_members": ["A", "B"],
            "legs": [
                {"leg_id": "L1", "item_id": "A", "direction": "OUT"},
                {"leg_id": "L2", "item_id": "A", "direction": "IN"},
            ],
            "boundaries": [
                {"after_legs": 0, "record_id": "W0", "tare_id": "T1",
                 "scale_id": "S1", "reading": 170},
                {"after_legs": 1, "record_id": "W1", "tare_id": "T1",
                 "scale_id": "S1", "reading": 140},
                {"after_legs": 2, "record_id": "W2", "tare_id": "T1",
                 "scale_id": "S1", "reading": 170},
            ],
        }
    ],
}


class DictLoadingTests(unittest.TestCase):
    def test_load_and_check(self):
        sc = scenario_from_dict(RECORDS)
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX1", "A", "L1", "L2")
        self.assertEqual(v.status, "IMPOSSIBLE")

    def test_round_trip(self):
        sc = scenario_from_dict(RECORDS)
        again = scenario_from_dict(scenario_to_dict(sc))
        self.assertTrue(check(again).feasible)
        self.assertEqual(scenario_to_dict(sc), scenario_to_dict(again))

    def test_boundary_as_pair(self):
        data = json.loads(json.dumps(RECORDS))
        chain = data["chains"][0]
        chain["boundaries"] = [
            [b["after_legs"], {k: v for k, v in b.items() if k != "after_legs"}]
            for b in chain["boundaries"]
        ]
        sc = scenario_from_dict(data)
        self.assertTrue(check(sc).feasible)

    def test_perturbed_record_is_infeasible(self):
        data = json.loads(json.dumps(RECORDS))
        data["chains"][0]["boundaries"][2]["reading"] = 200  # A comes back +30
        rep = check(scenario_from_dict(data))
        self.assertFalse(rep.feasible)
        self.assertTrue({"W0", "W2"} <= set(rep.minimal_core))

    def test_cli_main(self):
        from evidence_recon.__main__ import main
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as fh:
            json.dump(RECORDS, fh)
            path = fh.name
        try:
            rc = main([path, "--event", "BOX1", "A", "L1", "L2"])
            self.assertEqual(rc, 0)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
