"""Boundary and interleaving tests against the task's numeric envelope.

Covers:
* maximum envelope exactly (6 configs / 4 conditions / 3 rounds / 2 slots);
* a solved tree whose leaf paths really reach round 3 and include losses at
  rounds 1 and 2, with runtime/replay agreement;
* zero conditions (only all-normal);
* an under-budget instance where no robust tree exists (clean infeasibility);
* deterministic re-solve stability and bounded runtime.
"""

import time
import unittest

from pipeorch import __version__
from pipeorch.solver import solve
from pipeorch.verify import replay
from pipeorch.runtime import run_synthetic
from pipeorch.synthetic import (
    demo_instance,
    no_condition_instance,
    three_round_instance,
    underbudget_single_slot_instance,
)
from pipeorch.model import BuildStatus


class TestMaxEnvelope(unittest.TestCase):
    def test_demo_is_exactly_at_envelope(self):
        inst = demo_instance()
        self.assertEqual(len(inst.configs), 6)
        self.assertEqual(len(inst.conditions), 4)
        self.assertEqual(inst.max_rounds, 3)
        self.assertEqual(inst.slots, 2)

    def test_max_envelope_solves_and_replays_fast(self):
        inst = demo_instance()
        t0 = time.perf_counter()
        result = solve(inst)
        elapsed = time.perf_counter() - t0
        self.assertTrue(result.feasible)
        self.assertTrue(result.fully_identifiable)
        self.assertLess(elapsed, 10.0, msg=f"solve took {elapsed:.2f}s")
        report = replay(result)
        self.assertTrue(report.ok, msg="\n".join(report.mismatches))
        # Exhaustive coverage of every scenario and legal loss placement.
        self.assertGreaterEqual(report.trace_count, 5 * 3)
        self.assertGreater(report.loss_trace_count, 0)
        # Deterministic: solving again yields the same optimum and root batch.
        again = solve(inst)
        self.assertEqual(again.optimal_worst_time, result.optimal_worst_time)
        self.assertEqual(again.tree.batch, result.tree.batch)

    def test_demo_optimum_is_hand_checked_180(self):
        # Root must open the expensive distinguishing pair c0 (cold 100) and
        # c4 (cold 90): round cost 100; the worst adaptive/loss continuation
        # costs 80 (a cold img-clang round), giving worst-case 180s.
        result = solve(demo_instance())
        self.assertAlmostEqual(result.optimal_worst_time, 180.0, places=6)
        self.assertEqual(result.tree.batch, ("c0", "c4"))


class TestThreeRoundInterleaving(unittest.TestCase):
    def test_depth_three_paths_exist_and_verify(self):
        inst = three_round_instance()
        result = solve(inst)
        self.assertTrue(result.feasible)
        self.assertAlmostEqual(result.optimal_worst_time, 12.0, places=6)
        report = replay(result)
        self.assertTrue(report.ok, msg="\n".join(report.mismatches))
        depths = {}
        loss_rounds = set()
        for t in report.traces:
            depths[len(t.rounds)] = depths.get(len(t.rounds), 0) + 1
            if t.had_loss:
                loss_rounds.add(t.loss_round)
        # The optimizer's worst-case tree uses all three rounds on some paths.
        self.assertIn(3, depths, msg=depths)
        # Losses are exercised at round indices 0, 1 and 2 across the audit.
        self.assertEqual(loss_rounds, {0, 1, 2}, msg=loss_rounds)
        # Every depth-3 trace has exactly one loss somewhere or none.
        for t in report.traces:
            lost = sum(
                1 for r in t.rounds for e in r.observation if e is BuildStatus.LOST
            )
            self.assertLessEqual(lost, 1)

    def test_runtime_matches_depth_three_traces_with_loss_at_each_round(self):
        inst = three_round_instance()
        result = solve(inst)
        report = replay(result)
        # Execute every trace that has a loss and compare end-to-end.
        loss_traces = [t for t in report.traces if t.had_loss]
        self.assertTrue(loss_traces)
        seen_loss_rounds = set()
        for trace in loss_traces:
            seen_loss_rounds.add(trace.loss_round)
            record, runner = run_synthetic(
                result, trace.scenario_id, loss=(trace.loss_round, trace.loss_slot)
            )
            self.assertEqual(record.total_time, trace.total_time)
            self.assertEqual(record.diagnosis.label_id, trace.label)
            self.assertEqual(len(runner.losses_injected), 1)
            # The executed timeline really reached the claimed depth.
            self.assertEqual(len(record.rounds), len(trace.rounds))
        self.assertEqual(seen_loss_rounds, {0, 1, 2})

    def test_no_second_loss_assumed_after_first(self):
        inst = three_round_instance()
        result = solve(inst)
        report = replay(result)
        # Structural + behavioral: no trace may contain two LOST observations.
        for t in report.traces:
            lost_slots = [
                (r.round_index, j)
                for r in t.rounds
                for j, e in enumerate(r.observation)
                if e is BuildStatus.LOST
            ]
            self.assertLessEqual(len(lost_slots), 1)


class TestBoundarySituations(unittest.TestCase):
    def test_zero_conditions_is_single_normal_leaf(self):
        inst = no_condition_instance()
        result = solve(inst)
        self.assertTrue(result.feasible)
        self.assertEqual(result.optimal_worst_time, 0.0)
        self.assertEqual(result.tree.kind, "leaf")
        self.assertTrue(result.tree.diagnosis.is_normal)
        report = replay(result)
        self.assertTrue(report.ok, msg=report.mismatches)
        self.assertEqual(report.trace_count, 1)
        record, _ = run_synthetic(result, "normal")
        self.assertEqual(record.total_time, 0.0)
        self.assertTrue(record.diagnosis.is_normal)

    def test_underbudget_instance_is_reported_infeasible_not_crashing(self):
        inst = underbudget_single_slot_instance()
        result = solve(inst)
        self.assertFalse(result.feasible)
        self.assertEqual(result.tree, None)
        report = replay(result)
        self.assertFalse(report.ok)
        self.assertTrue(any("no identifying tree" in m for m in report.mismatches))
        from pipeorch.runtime import Orchestrator

        with self.assertRaises(RuntimeError):
            Orchestrator(result, _DummyRunner()).run()

    def test_public_api_imports_and_version(self):
        self.assertTrue(__version__)
        import pipeorch

        for name in (
            "Instance", "BuildConfig", "FaultCondition", "ForbiddenPattern",
            "ImageStartTime", "solve", "replay", "Orchestrator",
            "SyntheticRunner", "build_outcome_matrix", "equivalence_classes",
            "render_tree", "all_batches", "time_round",
        ):
            self.assertTrue(hasattr(pipeorch, name), msg=name)

    def test_tree_serializes_to_jsonable_dict(self):
        import json

        result = solve(demo_instance())
        payload = result.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("decision", text)
        # Every leaf carries a diagnosis.
        def leaves(node):
            if node["kind"] == "leaf":
                yield node
            else:
                for ch in node["children"]:
                    yield from leaves(ch["tree"])

        leaf_list = list(leaves(payload))
        self.assertTrue(leaf_list)
        for leaf in leaf_list:
            self.assertIn("diagnosis", leaf)
            self.assertTrue(leaf["diagnosis"]["scenarios"])


class _DummyRunner:
    def run(self, config, ctx):  # pragma: no cover - only used for the raise
        return BuildStatus.SUCCESS


if __name__ == "__main__":
    unittest.main()
