"""Core solver scenarios: normal optimum, error boundary, infeasibility and
the at-most-twelve-active-cells bound."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grid_privacy import (  # noqa: E402
    ActiveCellLimitError,
    SolveConfig,
    solve_dataset,
    solve_dict,
)


def merge_payload(tolerance=1.0, k=2):
    """Four leaves under two parents on a path a1-a2-b1-b2 (unit edges).

    T1 = [a1, b1] (p1), T2 = [a2, a2, b2, b2, b2] (p2, stay repeats).
    Mapping every leaf to its parent makes both published sequences [A, B];
    original lengths are 2 each, published A-B length is 1 -> error 1.
    """
    return {
        "name": "merge-first-time",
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
            {"u": "a1", "v": "a2", "w": 1.0},
            {"u": "a2", "v": "b1", "w": 1.0},
            {"u": "b1", "v": "b2", "w": 1.0},
        ],
        "trajectories": [
            {"trip_id": "T1", "participant": "p1", "cells": ["a1", "b1"]},
            {"trip_id": "T2", "participant": "p2",
             "cells": ["a2", "a2", "b2", "b2", "b2"]},
        ],
        "k": k,
        "error_tolerance": tolerance,
    }


class NormalScenarioTests(unittest.TestCase):
    def test_k1_keeps_identity_and_zero_error(self):
        payload = merge_payload(tolerance=0.0, k=1)
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        self.assertEqual(result["objective"]["dropped_levels"], 0)
        self.assertEqual(
            result["mapping"],
            {"a1": "a1", "a2": "a2", "b1": "b1", "b2": "b2"},
        )
        for t in result["published_trajectories"]:
            self.assertTrue(t["error_ok"])
            self.assertAlmostEqual(t["absolute_error"], 0.0, places=9)
            self.assertEqual(t["published_cells"], t["original_cells"]
                             if len(t["original_cells"]) == 2
                             else ["a2", "b2"])  # repeated runs merged

    def test_cheap_merge_is_optimal_when_error_allows(self):
        result = solve_dict(merge_payload(tolerance=1.0))
        self.assertEqual(result["status"], "optimal", result)
        self.assertEqual(result["objective"]["dropped_levels"], 4)
        self.assertEqual(
            result["mapping"],
            {"a1": "A", "a2": "A", "b1": "B", "b2": "B"},
        )
        # Single branch-and-bound pass; the optimum is found and the search
        # reports real leaf/node counters.
        self.assertEqual(result["search"]["search_passes"], 1)
        self.assertGreaterEqual(result["search"]["leaves_evaluated"], 1)
        self.assertGreater(result["search"]["nodes_visited"], 0)

    def test_error_boundary_is_exact(self):
        # The parent merge has error exactly 1.0.
        ok = solve_dict(merge_payload(tolerance=1.0))
        self.assertEqual(ok["status"], "optimal")
        tight = solve_dict(merge_payload(tolerance=0.999))
        self.assertEqual(tight["status"], "infeasible")
        self.assertIn("no_mapping_satisfies_constraints", tight["reason"])

    def test_relative_tolerance_semantics(self):
        # orig=2, pub=1 -> relative deviation 0.5.
        payload = merge_payload(tolerance={"absolute": 0.0, "relative": 0.5})
        self.assertEqual(solve_dict(payload)["status"], "optimal")
        payload = merge_payload(tolerance={"absolute": 0.0, "relative": 0.49})
        self.assertEqual(solve_dict(payload)["status"], "infeasible")

    def test_k_larger_than_participants_is_infeasible(self):
        payload = merge_payload(tolerance=100.0, k=3)
        result = solve_dict(payload)
        self.assertEqual(result["status"], "infeasible")
        self.assertIn("participant_threshold_unreachable", result["reason"])
        self.assertEqual(result["global"]["total_distinct_participants"], 2)

    def test_result_dict_is_json_serializable(self):
        result = solve_dict(merge_payload())
        text = json.dumps(result, ensure_ascii=False)
        again = json.loads(text)
        self.assertEqual(again["objective"]["dropped_levels"], 4)
        self.assertEqual(again["classes"][0]["participant_count"], 2)


class ActiveCellBoundTests(unittest.TestCase):
    def _wide_payload(self, n):
        nodes = [{"id": "R", "parent": None}]
        for i in range(n):
            nodes.append({"id": f"c{i}", "parent": "R"})
        edges = [{"u": f"c{i}", "v": f"c{(i + 1) % n}", "w": 1.0}
                 for i in range(n)]
        # Two participants split the ring into two long ordered trips.
        half = n // 2
        t1 = [f"c{i}" for i in range(half)]
        t2 = [f"c{i}" for i in range(half, n)]
        return {
            "hierarchy": {"nodes": nodes},
            "walk_edges": edges,
            "trajectories": [
                {"trip_id": "ring-a", "participant": "p1", "cells": t1},
                {"trip_id": "ring-b", "participant": "p2", "cells": t2},
            ],
            "k": 2,
            "error_tolerance": 10_000,
        }

    def test_exactly_twelve_active_cells_solves(self):
        payload = self._wide_payload(12)
        self.assertEqual(len({c for t in payload["trajectories"]
                              for c in t["cells"]}), 12)
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        # All cells are direct children of R; disjoint id sets can only become
        # the same published class when every cell maps to R.
        self.assertEqual(result["objective"]["dropped_levels"], 12)
        self.assertTrue(all(v == "R" for v in result["mapping"].values()))
        self.assertEqual(len(result["classes"]), 1)
        self.assertEqual(result["classes"][0]["participant_count"], 2)

    def test_thirteen_active_cells_rejected_by_default_bound(self):
        payload = self._wide_payload(13)
        with self.assertRaises(ActiveCellLimitError):
            solve_dict(payload)

    def test_thirteen_allowed_when_limit_explicitly_raised(self):
        payload = self._wide_payload(13)
        payload["max_active_cells"] = 13
        result = solve_dict(payload)
        self.assertEqual(result["status"], "optimal", result)
        self.assertEqual(result["objective"]["dropped_levels"], 13)

    def test_unlimited_config_via_dataset_api(self):
        from grid_privacy import build_dataset
        payload = self._wide_payload(14)
        ds = build_dataset(payload)
        result = solve_dataset(ds, SolveConfig(k=2, error_absolute=10_000,
                                               max_active_cells=None))
        self.assertEqual(result.status, "optimal")
        self.assertEqual(result.dropped_levels, 14)


class CliSmokeTests(unittest.TestCase):
    def test_cli_subprocess_roundtrip(self):
        payload = merge_payload()
        with tempfile.TemporaryDirectory() as tmp:
            inp = os.path.join(tmp, "case.json")
            out = os.path.join(tmp, "result.json")
            with open(inp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            root = ROOT
            env = dict(os.environ, PYTHONPATH=root)
            proc = subprocess.run(
                [sys.executable, "-m", "grid_privacy", "solve",
                 "-i", inp, "-o", out],
                cwd=root, env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(out, encoding="utf-8") as fh:
                result = json.load(fh)
            self.assertEqual(result["status"], "optimal")
            self.assertEqual(result["objective"]["dropped_levels"], 4)

    def test_cli_bad_input_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp = os.path.join(tmp, "missing.json")
            proc = subprocess.run(
                [sys.executable, "-m", "grid_privacy", "solve", "-i", inp],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("grid_privacy", proc.stderr)


if __name__ == "__main__":
    unittest.main()
