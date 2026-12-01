"""Tests for the leaf-path replay auditor and the runtime orchestrator.

Covers the spec's interleaving requirements:
* every scenario x every legal loss placement is replayed and labeled;
* static replay traces agree exactly with live SyntheticRunner execution;
* a path never contains more than one LOST, and nodes after a loss only have
  truthful edges;
* a round's two slot cases are fixed as one batch before results exist;
* the two slots really execute concurrently (threaded runner overlap).
"""

import time
import unittest

from pipeorch.model import (
    BuildConfig,
    BuildStatus,
    FaultCondition,
    ImageStartTime,
    Instance,
    Observation,
)
from pipeorch.runtime import BuildContext, Orchestrator, SyntheticRunner, run_synthetic
from pipeorch.solver import DecisionNode, LeafNode, solve
from pipeorch.synthetic import (
    demo_instance,
    indistinguishable_instance,
    tiny_two_config_instance,
)
from pipeorch.verify import replay


def walk_tree(node):
    yield node
    if isinstance(node, DecisionNode):
        for child in node.children.values():
            yield from walk_tree(child)


class TestReplayAudit(unittest.TestCase):
    def test_demo_instance_every_leaf_path_verified(self):
        inst = demo_instance()
        result = solve(inst)
        report = replay(result)
        self.assertTrue(report.ok, msg="\n".join(report.mismatches))
        self.assertTrue(report.time_matches)
        # 5 scenarios; exactly one no-loss trace per scenario plus loss traces.
        no_loss = [t for t in report.traces if not t.had_loss]
        self.assertEqual({t.scenario_id for t in no_loss}, set(inst.scenario_ids))
        self.assertEqual(len(no_loss), len(inst.scenario_ids))
        self.assertGreater(report.loss_trace_count, 0)
        # Every trace's leaf label contains its true scenario.
        for t in report.traces:
            self.assertIn(t.scenario_id, t.diagnosed_scenarios)
            self.assertTrue(t.label_ok, msg=t.errors)
            self.assertLessEqual(len(t.rounds), inst.max_rounds)
            lost = sum(
                1 for r in t.rounds for e in r.observation if e is BuildStatus.LOST
            )
            self.assertLessEqual(lost, 1)
        # The replayed worst time is the solver's optimum.
        self.assertAlmostEqual(report.worst_time_replayed, result.optimal_worst_time)

    def test_indistinguishable_instance_reports_class_and_passes(self):
        inst = indistinguishable_instance()
        result = solve(inst)
        report = replay(result)
        self.assertTrue(report.ok, msg="\n".join(report.mismatches))
        # Every trace that ends in the normal/f_lto class is labeled with the
        # joint class; no trace claims f_lto alone.
        class_traces = [
            t for t in report.traces if "f_lto" in t.label and t.label.startswith("class:")
        ]
        self.assertTrue(class_traces)
        for t in report.traces:
            if t.scenario_id in ("normal", "f_lto"):
                self.assertIn("f_lto", t.diagnosed_scenarios)
                self.assertIn("normal", t.diagnosed_scenarios)

    def test_replay_detects_a_bad_label(self):
        # Tamper with the leaf reached by the deterministic all-success edge
        # (the all-normal path of the tiny instance) and confirm the auditor
        # flags the label mismatch.  Targeting an explicit edge keeps the test
        # independent of hash-randomised set/dict iteration order.
        inst = tiny_two_config_instance()
        result = solve(inst)
        root = result.tree
        self.assertIsInstance(root, DecisionNode)
        normal_edge = Observation((BuildStatus.SUCCESS, BuildStatus.SUCCESS))
        leaf = root.children[normal_edge]
        self.assertIsInstance(leaf, LeafNode)
        self.assertTrue(leaf.diagnosis.is_normal)
        from pipeorch.solver import Diagnosis

        leaf.diagnosis = Diagnosis(
            label_id="wrong",
            scenario_ids=("f1",),
            condition_ids=("f1",),
            is_normal=False,
            inseparable=False,
        )
        report = replay(result)
        self.assertFalse(report.ok)
        self.assertTrue(any("does not contain true scenario" in m for m in report.mismatches))

    def test_tree_has_no_second_loss_edges_after_a_loss(self):
        inst = demo_instance()
        result = solve(inst)
        for node in walk_tree(result.tree):
            if not isinstance(node, DecisionNode):
                continue
            for obs, child in node.children.items():
                if not any(e is BuildStatus.LOST for e in obs):
                    continue
                # This edge consumed the one allowed loss; the child subtree
                # must not contain any LOST observation edge.
                for sub in walk_tree(child):
                    if isinstance(sub, DecisionNode):
                        for child_obs in sub.children:
                            self.assertFalse(
                                any(e is BuildStatus.LOST for e in child_obs),
                                msg=f"second loss edge under {obs}",
                            )

    def test_every_decision_batch_is_jointly_fixed(self):
        # Structural guarantee: a DecisionNode stores one batch used for the
        # whole round; children are keyed by complete observation tuples of
        # length == slots.
        inst = demo_instance()
        result = solve(inst)
        for node in walk_tree(result.tree):
            if isinstance(node, DecisionNode):
                self.assertEqual(len(node.batch), inst.slots)
                self.assertTrue(any(c is not None for c in node.batch))
                for obs in node.children:
                    self.assertEqual(len(obs), inst.slots)
                    # Every scheduled id is an allowed config.
                    for cid in node.batch:
                        if cid is not None:
                            self.assertIn(cid, inst.config_ids)


class TestRuntimeExecution(unittest.TestCase):
    def test_runtime_matches_replay_for_every_loss_plan(self):
        inst = demo_instance()
        result = solve(inst)
        report = replay(result)
        checked = 0
        for trace in report.traces:
            loss = (trace.loss_round, trace.loss_slot) if trace.had_loss else None
            record, runner = run_synthetic(result, trace.scenario_id, loss=loss)
            self.assertEqual(record.total_time, trace.total_time)
            self.assertEqual(record.diagnosis.label_id, trace.label)
            self.assertEqual(
                record.batch_sequence(),
                tuple(r.batch for r in trace.rounds),
            )
            self.assertEqual(
                record.observation_sequence(),
                tuple(r.observation for r in trace.rounds),
            )
            # The synthetic runner really injected the requested loss.
            if loss is not None:
                injected = [(r, s) for r, s, _cid in runner.losses_injected]
                self.assertEqual(injected, [loss])
            checked += 1
        self.assertEqual(checked, report.trace_count)
        self.assertGreater(checked, 10)

    def test_runtime_records_cold_hot_modes_and_parallel_round_time(self):
        inst = tiny_two_config_instance()
        result = solve(inst)
        record, _ = run_synthetic(result, "f1")
        self.assertEqual(len(record.rounds), 1)
        r0 = record.rounds[0]
        self.assertEqual(r0.batch, ("x0", "x0"))
        self.assertEqual(len(r0.slots), 2)
        # First use of imgA on both slots is cold (10s start).
        for s in r0.slots:
            self.assertEqual(s.start_mode, "cold")
            self.assertEqual(s.start_cost, 10.0)
            self.assertEqual(s.duration, 10.0)
        # Round wall time is the max, not the sum of the two slots.
        self.assertEqual(r0.round_duration, 10.0)
        self.assertEqual(record.total_time, 10.0)
        self.assertEqual(record.diagnosis.condition_ids, ("f1",))

    def test_affinity_hot_mode_observed_on_loss_recovery_path(self):
        inst = indistinguishable_instance()
        result = solve(inst)
        # Scenario normal with loss at root slot 0 (config a): the tree takes
        # the [LOST|PASS] branch and re-runs a in slot 0 -> hot start.
        record, runner = run_synthetic(result, "normal", loss=(0, 0))
        modes = [(r.round_index, [(s.config_id, s.start_mode, s.start_cost) for s in r.slots])
                 for r in record.rounds]
        self.assertEqual(len(record.rounds), 2)
        r1 = record.rounds[1]
        self.assertEqual(r1.slots[0].config_id, "a")
        self.assertEqual(r1.slots[0].start_mode, "hot")
        self.assertEqual(r1.slots[0].start_cost, 10.0)
        self.assertEqual(record.total_time, 100.0 + 10.0)
        self.assertEqual(record.diagnosis.label_id, "class:f_lto+normal")
        self.assertTrue(record.diagnosis.inseparable)
        # Loss was injected exactly once.
        statuses = [c[3] for c in runner.calls]
        self.assertEqual(statuses.count(BuildStatus.LOST), 1)

    def test_threaded_runner_executes_slots_concurrently(self):
        # Two 0.15s builds in one 2-slot round must overlap: wall time must be
        # well below the serial sum (0.30s).
        configs = [
            BuildConfig("t0", {"k": "0"}, "imgT"),
            BuildConfig("t1", {"k": "1"}, "imgT"),
        ]
        inst = Instance(
            configs=configs,
            conditions=[FaultCondition("f0", {"k": "0"})],
            image_times={"imgT": ImageStartTime(cold=1.0, hot=1.0)},
            max_rounds=1,
            slots=2,
        )
        result = solve(inst)

        class SleepingRunner:
            def __init__(self):
                self.start_times = []

            def run(self, config: BuildConfig, ctx: BuildContext) -> BuildStatus:
                self.start_times.append((ctx.slot, time.monotonic()))
                time.sleep(0.15)
                return BuildStatus.SUCCESS

        runner = SleepingRunner()
        t0 = time.monotonic()
        record = Orchestrator(result, runner, concurrent=True).run()
        wall = time.monotonic() - t0
        self.assertLess(wall, 0.28, msg=f"slots did not overlap: {wall:.3f}s")
        self.assertEqual(len(record.rounds), 1)
        self.assertEqual(len(record.rounds[0].slots), 2)

    def test_orchestrator_raises_when_tree_lacks_edge(self):
        inst = tiny_two_config_instance()
        result = solve(inst)
        root = result.tree
        self.assertIsInstance(root, DecisionNode)
        pass_obs = Observation((BuildStatus.SUCCESS, BuildStatus.SUCCESS))
        self.assertIn(pass_obs, root.children)
        removed = root.children.pop(pass_obs)

        class AllSuccessRunner:
            def run(self, config, ctx):
                return BuildStatus.SUCCESS

        try:
            with self.assertRaises(RuntimeError):
                Orchestrator(result, AllSuccessRunner()).run()
        finally:
            root.children[pass_obs] = removed
        # After restoring, execution succeeds again.
        record = Orchestrator(result, AllSuccessRunner()).run()
        self.assertEqual(record.diagnosis.label_id, "normal")


if __name__ == "__main__":
    unittest.main()
