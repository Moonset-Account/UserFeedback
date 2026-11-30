"""End-to-end planner tests: optimal trajectories and replay legality."""

from __future__ import annotations

import random
import unittest
from itertools import combinations

from planner import (
    SLOTS_PER_NODE,
    Problem,
    StepSpec,
    greedy_problem,
    solve_problem,
    tensor_label,
)
from planner.engine import Engine
from planner.replay import replay

from factories import (
    alternating_chain,
    counterexample_problem,
    fusion_problem,
    weight_fetch_problem,
)


class OptimalTrajectoryTest(unittest.TestCase):
    def test_single_step_runs_immediately(self) -> None:
        p = Problem.build(
            weights=[],
            steps=[StepSpec("a", 0, 3, "v", "fp16")],
            node_memory=(10, 10),
            link_time=2,
        )
        r = solve_problem(p)
        self.assertTrue(r.feasible)
        self.assertEqual(r.makespan, 3)
        r.replay.assert_valid()
        self.assertEqual(r.segments[0].start, 0)
        self.assertEqual(r.segments[0].finish, 3)

    def test_parallel_steps_use_both_nodes_and_slots(self) -> None:
        steps = [
            StepSpec("a", 0, 2, "v", "fp16"),
            StepSpec("b", 0, 2, "v", "fp16"),
            StepSpec("c", 1, 2, "v", "fp16"),
            StepSpec("d", 1, 2, "v", "fp16"),
        ]
        p = Problem.build(weights=[], steps=steps, node_memory=(20, 20), link_time=1)
        r = solve_problem(p)
        r.replay.assert_valid()
        self.assertEqual(r.makespan, 2)
        # All four activities occupy the two slots on the two nodes at [0, 2).
        slots_used = {(s.node, s.slot) for s in r.segments}
        self.assertEqual(len(slots_used), 2 * SLOTS_PER_NODE)
        self.assertTrue(all(s.start == 0 and s.finish == 2 for s in r.segments))

    def test_weight_fetch_across_link_and_variant_distinction(self) -> None:
        p = weight_fetch_problem()
        r = solve_problem(p)
        r.replay.assert_valid()
        # transfer [0,2], s1 [2,5], second transfer can overlap compute [2,4],
        # s2 starts only at 5 once s1 finishes -> makespan 7.
        self.assertEqual(r.makespan, 7)
        weight_transfers = [t for t in r.transfers if t.kind == "weight"]
        self.assertEqual(len(weight_transfers), 2)
        labels = {t.label for t in weight_transfers}
        self.assertEqual(len(labels), 2)  # distinct (version, precision) variants
        # Link serialization: no overlapping transfer intervals.
        ordered = sorted(r.transfers, key=lambda t: t.start)
        for earlier, later in zip(ordered, ordered[1:]):
            self.assertLessEqual(earlier.finish, later.start)

    def test_fusion_workspace_duration_and_internal_edge(self) -> None:
        p = fusion_problem()
        r = solve_problem(p)
        r.replay.assert_valid()
        fusion_segments = [s for s in r.segments if s.kind == "fusion"]
        self.assertEqual(len(fusion_segments), 1)
        seg = fusion_segments[0]
        self.assertEqual(seg.workspace, 1 + 2 + 4)  # member workspaces + fusion ws
        self.assertEqual(seg.finish - seg.start, 2 + 3)
        # Internal fusion edge is never materialized / transferred.
        self.assertNotIn(tensor_label("f1"), {t.label for t in r.transfers})
        # External edge f2 -> f3 still crosses the link.
        self.assertIn(tensor_label("f2"), {t.label for t in r.transfers})

    def test_alternating_chain_serializes_on_link(self) -> None:
        p = alternating_chain(length=5, horizon=20)
        r = solve_problem(p)
        r.replay.assert_valid()
        # Each hop: 2 compute + 2 transfer, last step compute only -> 18.
        self.assertEqual(r.makespan, 18)
        self.assertEqual(len([t for t in r.transfers if t.kind == "tensor"]), 4)

    def test_infeasible_when_horizon_too_tight(self) -> None:
        p = alternating_chain(length=5, horizon=5)
        r = solve_problem(p)
        self.assertFalse(r.feasible)
        self.assertIsNone(r.makespan)

    def test_infeasible_when_workspace_exceeds_cap(self) -> None:
        p = Problem.build(
            weights=[],
            steps=[StepSpec("x", 0, 2, "v", "fp16", workspace=30)],
            node_memory=(10, 10),
            link_time=1,
        )
        r = solve_problem(p)
        self.assertFalse(r.feasible)

    def test_deterministic_schedule(self) -> None:
        p = alternating_chain(length=4, horizon=20)
        r1 = solve_problem(p)
        r2 = solve_problem(p)
        key = lambda r: sorted(
            (s.activity_id, s.node, s.slot, s.start, s.finish) for s in r.segments
        )
        self.assertEqual(key(r1), key(r2))
        self.assertEqual(
            sorted((t.label, t.start, t.finish) for t in r1.transfers),
            sorted((t.label, t.start, t.finish) for t in r2.transfers),
        )


class ReadRetentionTest(unittest.TestCase):
    def test_tensor_retained_until_last_consumer_finishes(self) -> None:
        # Producer on node 0, two staggered consumers on node 1.
        steps = [
            StepSpec("p", 0, 1, "v", "fp16", output_size=4),
            StepSpec("c1", 1, 1, "v", "fp16", deps=("p",)),
            StepSpec("c2", 1, 2, "v", "fp16", deps=("p",)),
        ]
        p = Problem.build(weights=[], steps=steps, node_memory=(50, 50), link_time=1)
        r = solve_problem(p)
        r.replay.assert_valid()
        nm1 = r.replay.node_memory[1]
        intervals = [iv for iv in nm1.tensor_intervals if iv[0] == tensor_label("p")]
        self.assertEqual(len(intervals), 1)
        _, arrival, release, size = intervals[0]
        self.assertEqual(size, 4)
        c2 = next(s for s in r.segments if "c2" in s.members)
        # The copy must survive until the later consumer c2 completes.
        self.assertEqual(release, c2.finish)
        self.assertLessEqual(arrival, min(s.start for s in r.segments if s.node == 1))

    def test_memory_cap_blocks_overlapping_workspaces(self) -> None:
        # Two node-0 activities each need 8 of a 10-unit cap simultaneously.
        steps = [
            StepSpec("a", 0, 2, "v", "fp16", workspace=8),
            StepSpec("b", 0, 2, "v", "fp16", workspace=8),
        ]
        p = Problem.build(weights=[], steps=steps, node_memory=(10, 10), link_time=1)
        r = solve_problem(p)
        r.replay.assert_valid()
        # They cannot share a time window: serialized, makespan 4.
        self.assertEqual(r.makespan, 4)
        segs = sorted(r.segments, key=lambda s: s.start)
        self.assertLessEqual(segs[0].finish, segs[1].start)


class CounterexampleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.problem = counterexample_problem()
        self.optimal = solve_problem(self.problem)
        self.greedy = greedy_problem(self.problem)

    def test_both_trajectories_are_legal(self) -> None:
        self.optimal.replay.assert_valid()
        self.greedy.replay.assert_valid()

    def test_greedy_public_tensor_blocks_critical_path(self) -> None:
        # The reusable public tensor t:A has two consumers; t:B has one but
        # feeds the long critical chain.  Greedy must choose t:A first.
        first_transfer = self.greedy.transfers[0].label
        self.assertEqual(first_transfer, tensor_label("A"))
        self.assertLess(self.optimal.makespan, self.greedy.makespan)
        # Exact hand-computed values: optimum 9, greedy 11.
        self.assertEqual(self.optimal.makespan, 9)
        self.assertEqual(self.greedy.makespan, 11)

    def test_optimum_moves_critical_tensor_first(self) -> None:
        self.assertEqual(self.optimal.transfers[0].label, tensor_label("B"))
        # P starts immediately when t:B arrives at slot 4.
        p_seg = next(s for s in r_segments(self.optimal) if "P" in s.members)
        self.assertEqual(p_seg.start, 4)


def r_segments(result):
    return result.segments


class BruteForceCrossCheckTest(unittest.TestCase):
    """Independent enumeration of every legal event-time trajectory."""

    @staticmethod
    def _brute_opt(problem: Problem):
        eng = Engine(problem)
        horizon = problem.horizon
        best = [None]
        seen = set()

        def rec() -> None:
            key = (eng.t, eng._state_key())
            if key in seen:
                return
            seen.add(key)
            if len(eng.completed) == len(eng.step_by_id):
                mk = max((s.finish for s in eng.segments), default=0)
                if best[0] is None or mk < best[0]:
                    best[0] = mk
                return
            t = eng.t
            if t >= horizon:
                return
            acts = eng._startable_activities(t)
            all_combos: list = [()]
            for r in range(1, len(acts) + 1):
                all_combos += list(combinations(acts, r))
            combos = []
            for combo in all_combos:
                used = [len(eng.busy[0]), len(eng.busy[1])]
                ok = True
                for a in combo:
                    used[a.node] += 1
                    if used[a.node] > SLOTS_PER_NODE:
                        ok = False
                        break
                if ok:
                    combos.append(combo)
            link_free = eng.inflight_transfer is None and t >= eng.link_busy_until
            cands = eng.transfer_candidates(t) if link_free else []
            for combo in combos:
                ll = len(eng.undo_log)
                for a in combo:
                    eng.start_activity(a, t)
                rec()
                for trc in cands:
                    l2 = len(eng.undo_log)
                    eng.start_transfer(*trc, t)
                    rec()
                    eng._rollback(l2)
                eng._rollback(ll)
            if link_free:
                for trc in cands:
                    ll = len(eng.undo_log)
                    eng.start_transfer(*trc, t)
                    rec()
                    eng._rollback(ll)
            if eng.running or eng.inflight_transfer:
                nxt = eng.next_event()
                if nxt and nxt > t:
                    ll = len(eng.undo_log)
                    eng.advance(nxt)
                    rec()
                    eng._rollback(ll)
                    eng.t = t

        rec()
        return best[0]

    def test_matches_engine_on_random_tiny_instances(self) -> None:
        rng = random.Random(123)
        mismatches = 0
        for _ in range(40):
            nsteps = rng.randint(1, 5)
            steps = []
            for i in range(nsteps):
                deps = tuple(f"s{j}" for j in range(i) if rng.random() < 0.4)
                steps.append(
                    StepSpec(
                        f"s{i}",
                        rng.randint(0, 1),
                        rng.randint(1, 3),
                        "v",
                        "fp16",
                        deps=deps,
                        output_size=rng.randint(0, 2),
                    )
                )
            problem = Problem.build(
                weights=[],
                steps=steps,
                node_memory=(30, 30),
                link_time=rng.choice([1, 2]),
                horizon=rng.choice([6, 8, 10]),
            )
            brute = self._brute_opt(problem)
            result = solve_problem(problem)
            engine = result.makespan if result.feasible else None
            if brute != engine:
                mismatches += 1
        self.assertEqual(mismatches, 0)


class EdgeCaseTest(unittest.TestCase):
    def test_zero_size_payloads_occupy_link_but_not_memory(self) -> None:
        from planner import WeightRef, WeightSpec

        weights = [WeightSpec("z", 0, "v", "fp16", home_node=0)]
        steps = [
            StepSpec("a", 0, 1, "v", "fp16", output_size=0),
            StepSpec(
                "b", 1, 1, "v", "fp16",
                requires=(WeightRef("z", "v", "fp16"),),
                deps=("a",),
            ),
        ]
        p = Problem.build(
            weights=weights, steps=steps, node_memory=(1, 1),
            link_time=1, horizon=5,
        )
        r = solve_problem(p)
        r.replay.assert_valid()
        self.assertEqual(r.makespan, 3)
        # Both zero-size transfers still serialize on the link.
        self.assertEqual(len(r.transfers), 2)
        for nm in r.replay.node_memory:
            self.assertEqual(nm.peak, 0)

    def test_same_node_dependency_needs_no_transfer(self) -> None:
        steps = [
            StepSpec("a", 0, 2, "v", "fp16", output_size=5),
            StepSpec("b", 0, 1, "v", "fp16", deps=("a",)),
        ]
        p = Problem.build(weights=[], steps=steps, node_memory=(20, 20), link_time=2)
        r = solve_problem(p)
        r.replay.assert_valid()
        self.assertEqual(r.transfers, [])
        self.assertEqual(r.makespan, 3)

    def test_shared_weight_variant_transferred_once(self) -> None:
        from planner import WeightRef, WeightSpec

        weights = [WeightSpec("shared", 6, "v", "fp16", home_node=0)]
        steps = [
            StepSpec("x", 1, 2, "v", "fp16",
                     requires=(WeightRef("shared", "v", "fp16"),)),
            StepSpec("y", 1, 2, "v", "fp16",
                     requires=(WeightRef("shared", "v", "fp16"),)),
        ]
        p = Problem.build(weights=weights, steps=steps, node_memory=(20, 20), link_time=2)
        r = solve_problem(p)
        r.replay.assert_valid()
        weight_transfers = [t for t in r.transfers if t.kind == "weight"]
        self.assertEqual(len(weight_transfers), 1)

    def test_link_transfer_overlaps_independent_compute(self) -> None:
        from planner import WeightRef, WeightSpec

        weights = [WeightSpec("w", 4, "v", "fp16", home_node=0)]
        steps = [
            StepSpec("long", 0, 5, "v", "fp16"),
            StepSpec("remote", 1, 1, "v", "fp16",
                     requires=(WeightRef("w", "v", "fp16"),)),
        ]
        p = Problem.build(weights=weights, steps=steps, node_memory=(20, 20),
                          link_time=2, horizon=8)
        r = solve_problem(p)
        r.replay.assert_valid()
        tr = next(t for t in r.transfers if t.kind == "weight")
        long_seg = next(s for s in r.segments if "long" in s.members)
        self.assertTrue(tr.start < long_seg.finish and tr.finish > long_seg.start)
        remote_seg = next(s for s in r.segments if "remote" in s.members)
        self.assertEqual(remote_seg.start, tr.finish)


class ReplayRejectsIllegalInputTest(unittest.TestCase):
    def test_replay_flags_link_overlap(self) -> None:
        p = counterexample_problem()
        good = solve_problem(p)
        # Forge a second transfer overlapping the first on the single link.
        from planner.engine import Transfer

        forged = list(good.transfers)
        first = forged[0]
        forged.append(
            Transfer(
                label="t:fake",
                kind="tensor",
                source=0,
                target=1,
                start=first.start,
                finish=first.finish,
                size=1,
            )
        )
        rp = replay(p, good.segments, forged)
        self.assertFalse(rp.feasible)
        self.assertTrue(any("link overlap" in v for v in rp.violations))


if __name__ == "__main__":
    unittest.main()
