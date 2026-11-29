import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from bruteforce import brute_force_min_cost
from weight_versions import (
    WeightVersionManager,
    plan_transfers,
    read,
    replay_plan,
    write,
)

# Sample scenario: one pipeline stage, microbatches interleaved with
# gradient updates.  Six weight versions (<= the required twelve) are
# created; old versions are shared, cancelled, recomputed and read back.
SIZES = {0: 4, 1: 3, 2: 5, 3: 2, 4: 4, 5: 3}
COSTS = {0: 10, 1: 6, 2: 8, 3: 1, 4: 5, 5: 7}
CAPACITY = 9


def build_sample_scenario():
    """Drive the manager through an async-pipeline schedule.

    Returns (manager, events, expected_reads, checkpoints) where
    expected_reads is the ordered list of (microbatch, version) that
    forward/backward/recompute calls observed, and checkpoints are
    (label, version, actual_refcount, expected_refcount) sampled at the
    moment the label describes.
    """
    mgr = WeightVersionManager()
    events = [write(0)]  # initial weights materialise as v0
    expected_reads = []
    checkpoints = []

    def fwd(mb):
        v = mgr.forward(mb)
        events.append(read(v))
        expected_reads.append((mb, v))

    def upd():
        events.append(write(mgr.update_weights()))

    def bwd(mb):
        v = mgr.backward(mb)
        events.append(read(v))
        expected_reads.append((mb, v))

    def rec(mb):
        v = mgr.recompute(mb)
        events.append(read(v))
        expected_reads.append((mb, v))

    fwd("m1")                    # m1 pins v0
    upd()                        # v1: weights updated by another microbatch
    fwd("m2")                    # m2 and m3 share v1
    fwd("m3")
    upd()                        # v2
    fwd("m4")                    # m4 pins v2
    bwd("m1")                    # must read stale v0 although v2 is current
    mgr.cancel("m3")             # releases only m3's own reference to v1
    checkpoints.append(("after cancel m3", 1, mgr.refcount(1), 1))
    rec("m2")                    # activation recompute still reads v1
    upd()                        # v3
    fwd("m5")
    bwd("m2")                    # v1's last pin is released here
    checkpoints.append(("after backward m2", 1, mgr.refcount(1), 0))
    mgr.cancel("m4")             # v2 becomes collectable
    upd()                        # v4
    fwd("m6")
    bwd("m5")                    # reads v3
    upd()                        # v5
    fwd("m7")
    bwd("m6")                    # reads v4
    bwd("m7")                    # reads v5
    return mgr, events, expected_reads, checkpoints


class TestSampleScenario(unittest.TestCase):
    def setUp(self):
        self.mgr, self.events, self.expected_reads, self.checkpoints = (
            build_sample_scenario()
        )

    def test_scenario_uses_at_most_twelve_versions(self):
        versions = {v for _, v in self.events}
        self.assertEqual(versions, {0, 1, 2, 3, 4, 5})
        self.assertLessEqual(len(versions), 12)

    def test_manager_checkpoints_and_final_state(self):
        for label, version, actual, expected in self.checkpoints:
            self.assertEqual(actual, expected, msg=label)
        # m3's cancel did not kill shared v1; m2's backward did.
        self.assertFalse(self.mgr.is_live(1))
        self.assertFalse(self.mgr.is_live(2))
        # Only the current version remains live at the end.
        self.assertEqual(self.mgr.live_versions(), frozenset({5}))
        for v in range(6):
            self.assertEqual(self.mgr.refcount(v), 0)

    def test_recompute_and_backward_of_same_microbatch_agree(self):
        m2_reads = [v for mb, v in self.expected_reads if mb == "m2"]
        self.assertEqual(m2_reads, [1, 1, 1])  # forward, recompute, backward


class TestSampleReplay(unittest.TestCase):
    def test_replay_serves_every_recorded_version_under_capacity(self):
        _, events, expected_reads, _ = build_sample_scenario()
        plan = plan_transfers(events, SIZES, COSTS, CAPACITY)
        self.assertTrue(plan.feasible)

        # The DP optimum matches the exhaustive optimum on this trace.
        self.assertEqual(
            plan.total_cost,
            brute_force_min_cost(events, SIZES, COSTS, CAPACITY),
        )

        report = replay_plan(events, plan, SIZES, COSTS)
        self.assertTrue(report.consistent)
        self.assertTrue(report.capacity_respected)

        # Every read observed exactly the identifier recorded at forward.
        self.assertEqual(len(report.reads), len(expected_reads))
        for observation, (mb, version) in zip(report.reads, expected_reads):
            self.assertEqual(
                observation.version,
                version,
                msg=f"read #{observation.index} of microbatch {mb}",
            )

        # Peak residency never exceeds the fixed budget, and the replayed
        # peak matches the planner's own accounting.
        self.assertLessEqual(report.peak_resident_bytes, CAPACITY)
        self.assertEqual(report.peak_resident_bytes, plan.peak_resident_bytes)
        for step in plan.steps:
            self.assertLessEqual(step.resident_bytes, CAPACITY)

        # Replayed transfer cost matches the planned optimum.
        self.assertEqual(report.total_transfer_cost, plan.total_cost)

    def test_replay_rejects_infeasible_plan(self):
        _, events, _, _ = build_sample_scenario()
        plan = plan_transfers(events, SIZES, COSTS, capacity=1)  # too small
        self.assertFalse(plan.feasible)
        with self.assertRaises(ValueError):
            replay_plan(events, plan, SIZES, COSTS)


if __name__ == "__main__":
    unittest.main()
