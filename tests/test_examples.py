"""The shipped example files must behave as documented in the README."""

import json
import os
import unittest

from evidence_recon import check, evaluate_event, scenario_from_dict

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(os.path.dirname(HERE), "examples")


def _load(name):
    with open(os.path.join(EXAMPLES, name), encoding="utf-8") as fh:
        return scenario_from_dict(json.load(fh))


class ExampleTests(unittest.TestCase):
    def test_clean_reseal_is_consistent(self):
        sc = _load("clean_reseal.json")
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX-7", "PHONE", "L1", "L2")
        # The clock returns to exactly its start reading: no change.
        self.assertEqual(v.status, "IMPOSSIBLE")
        self.assertEqual(v.delta_range, (0, 0))

    def test_joint_conflict_has_small_core(self):
        sc = _load("joint_conflict.json")
        rep = check(sc)
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.minimal_core), {"W0", "W2"})
        self.assertTrue(rep.core_individually_explainable)
        self.assertIn("L1", rep.implicated_legs)
        self.assertIn("L2", rep.implicated_legs)
        # The re-seal on the same seal number is what tells the story: W0 and
        # W2 are both taken under seal SEAL-90210 but disagree by 43 units.
        seals = {w.seal_id for w in sc.all_weighings()}
        self.assertEqual(seals, {"SEAL-90210"})

    def test_joint_conflict_event_cannot_be_evaluated(self):
        sc = _load("joint_conflict.json")
        v = evaluate_event(sc, "BOX-9", "DRIVE", "L1", "L2")
        self.assertEqual(v.status, "INFEASIBLE")
        self.assertFalse(v.feasible)


if __name__ == "__main__":
    unittest.main()
