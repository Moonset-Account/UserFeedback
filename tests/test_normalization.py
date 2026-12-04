"""Tests for record normalization and the statement's counting/merge rules.

Covered statement requirements:

* A single stay split into three records still counts as ONE participant.
* Records may arrive interleaved across trips/participants; ordering is taken
  from an explicit order field or the input position.
* Trajectories of originally different lengths can become the same published
  class for the first time after mapping + consecutive merging.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from grid_privacy import solve_dict  # noqa: E402


def tree_payload():
    return {
        "hierarchy": {"nodes": [
            {"id": "R", "parent": None},
            {"id": "A", "parent": "R"},
            {"id": "B", "parent": "R"},
            {"id": "a1", "parent": "A"},
            {"id": "a2", "parent": "A"},
            {"id": "b1", "parent": "B"},
            {"id": "b2", "parent": "B"},
        ]},
        "walk_edges": [
            {"u": "a1", "v": "a2", "w": 1},
            {"u": "a2", "v": "b1", "w": 1},
            {"u": "b1", "v": "b2", "w": 1},
        ],
    }


class StaySplitTests(unittest.TestCase):
    def test_three_records_of_one_stay_count_as_one_person(self):
        payload = tree_payload()
        payload.update(
            {
                "k": 2,
                "error_tolerance": 100,
                "records": [
                    # p1 stays at a1; the stay is split into three records.
                    {"participant": "p1", "trip_id": "stay-trip", "cell": "a1"},
                    {"participant": "p1", "trip_id": "stay-trip", "cell": "a1"},
                    {"participant": "p1", "trip_id": "stay-trip", "cell": "a1"},
                    # p2 walks from a2 to b1 (interleaved later in the stream?
                    # here listed after; ordering defaults to insertion order).
                    {"participant": "p2", "trip_id": "walk", "cell": "a2"},
                    {"participant": "p2", "trip_id": "walk", "cell": "b1"},
                ],
            }
        )
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        # The stay trip always compresses to a single published cell m(a1).
        # For the two trips to share one class, p2's two cells must merge to
        # the same node too; chain(a2) and chain(b1) intersect only at R, and
        # then m(a1) must be R as well -> 2+2+2 = 6 dropped levels.
        self.assertEqual(result["objective"]["dropped_levels"], 6)
        self.assertEqual(
            result["mapping"], {"a1": "R", "a2": "R", "b1": "R"}
        )
        stay = next(
            t for t in result["published_trajectories"]
            if t["trip_id"] == "stay-trip"
        )
        self.assertEqual(stay["original_cells"], ["a1", "a1", "a1"])
        self.assertEqual(stay["published_cells"], ["R"])
        self.assertEqual(len(result["classes"]), 1)
        cls = result["classes"][0]
        self.assertEqual(cls["sequence"], ["R"])
        # Three stay records must not inflate the participant count: exactly
        # the two distinct people p1 and p2 support the published trajectory.
        self.assertEqual(sorted(cls["participants"]), ["p1", "p2"])
        self.assertEqual(cls["participant_count"], 2)
        self.assertEqual(result["global"]["total_distinct_participants"], 2)

    def test_stay_records_count_one_with_k1_identity(self):
        payload = tree_payload()
        payload.update(
            {
                "k": 1,
                "error_tolerance": 0,
                "records": [
                    {"participant": "p1", "trip_id": "stay", "cell": "a1"},
                    {"participant": "p1", "trip_id": "stay", "cell": "a1"},
                    {"participant": "p1", "trip_id": "stay", "cell": "a1"},
                ],
            }
        )
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        self.assertEqual(result["objective"]["dropped_levels"], 0)
        self.assertEqual(result["mapping"]["a1"], "a1")
        report = result["published_trajectories"][0]
        # Consecutive repeated published cells merge: three records -> one cell.
        self.assertEqual(report["published_cells"], ["a1"])
        self.assertAlmostEqual(report["estimated_length"], 0.0)
        cls = result["classes"][0]
        self.assertEqual(cls["sequence"], ["a1"])
        self.assertEqual(cls["participants"], ["p1"])
        self.assertEqual(cls["participant_count"], 1)
        self.assertEqual(result["global"]["total_distinct_participants"], 1)

    def test_interleaved_records_grouped_and_ordered(self):
        payload = tree_payload()
        payload.update(
            {
                "k": 1,
                "error_tolerance": 0,
                # Global record stream interleaves two trips; order fields are
                # deliberately shuffled in insertion order.
                "records": [
                    {"participant": "p1", "trip_id": "t1", "cell": "b2", "order": 1},
                    {"participant": "p2", "trip_id": "t2", "cell": "a1", "order": 0},
                    {"participant": "p1", "trip_id": "t1", "cell": "a1", "order": 0},
                    {"participant": "p2", "trip_id": "t2", "cell": "b2", "order": 1},
                ],
            }
        )
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        by_id = {t["trip_id"]: t for t in result["published_trajectories"]}
        # Ordering by 'order' reconstructs p1: a1 -> b2 and p2: a1 -> b2.
        self.assertEqual(by_id["t1"]["original_cells"], ["a1", "b2"])
        self.assertEqual(by_id["t2"]["original_cells"], ["a1", "b2"])
        self.assertAlmostEqual(by_id["t1"]["original_length"], 3.0)
        # Both trips are identical even at original level -> one class, two
        # distinct participants despite the interleaved record stream.
        self.assertEqual(len(result["classes"]), 1)
        self.assertEqual(result["classes"][0]["participant_count"], 2)


class FirstTimeSameClassTests(unittest.TestCase):
    def test_different_raw_lengths_become_same_class_after_coarsening(self):
        payload = tree_payload()
        payload.update(
            {
                "k": 2,
                "error_tolerance": 1.0,
                "trajectories": [
                    # Short route across the two coarse regions.
                    {"trip_id": "T1", "participant": "p1", "cells": ["a1", "b1"]},
                    # Longer raw record list: repeats from a stay and a different
                    # pair of fine cells; different length and different ids.
                    {
                        "trip_id": "T2",
                        "participant": "p2",
                        "cells": ["a2", "a2", "b2", "b2", "b2"],
                    },
                ],
            }
        )
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        # Cheapest merge: each of the four active leaves moves one layer to
        # its parent -> 4 dropped levels.
        self.assertEqual(result["objective"]["dropped_levels"], 4)
        self.assertEqual(
            result["mapping"],
            {"a1": "A", "a2": "A", "b1": "B", "b2": "B"},
        )
        seqs = {t["trip_id"]: t["published_cells"]
                for t in result["published_trajectories"]}
        self.assertEqual(seqs["T1"], ["A", "B"])
        # Repeated coarse cells from the stay runs are merged.
        self.assertEqual(seqs["T2"], ["A", "B"])
        self.assertEqual(len(result["classes"]), 1)
        cls = result["classes"][0]
        self.assertEqual(cls["sequence"], ["A", "B"])
        self.assertEqual(sorted(cls["participants"]), ["p1", "p2"])
        self.assertEqual(cls["participant_count"], 2)
        self.assertTrue(result["global"]["all_classes_satisfy_k"])
        self.assertTrue(result["global"]["all_per_trip_errors_ok"])
        # Distances: original T1 a1->b1 = 2; T2 compressed-equivalent a2->b2 = 2.
        # Published A->B shortest leaf route = a2-b1 = 1 for both.
        reports = {t["trip_id"]: t for t in result["published_trajectories"]}
        self.assertAlmostEqual(reports["T1"]["original_length"], 2.0)
        self.assertAlmostEqual(reports["T2"]["original_length"], 2.0)
        self.assertAlmostEqual(reports["T1"]["estimated_length"], 1.0)
        self.assertAlmostEqual(reports["T2"]["estimated_length"], 1.0)

    def test_same_participant_multiple_trips_counts_once(self):
        payload = tree_payload()
        payload.update(
            {
                "k": 2,
                "error_tolerance": 100,
                "trajectories": [
                    {"trip_id": "u1-t1", "participant": "u1", "cells": ["a1", "b1"]},
                    {"trip_id": "u1-t2", "participant": "u1", "cells": ["a2", "b2"]},
                    {"trip_id": "u2-t1", "participant": "u2", "cells": ["a1", "a2"]},
                ],
            }
        )
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        for cls in result["classes"]:
            self.assertGreaterEqual(cls["participant_count"], 2)
        # The class containing u1's two trips must list u1 exactly once.
        joined = [c for c in result["classes"] if "u1" in c["participants"]]
        self.assertTrue(joined)
        for cls in joined:
            self.assertEqual(len(cls["participants"]), len(set(cls["participants"])))


if __name__ == "__main__":
    unittest.main()
