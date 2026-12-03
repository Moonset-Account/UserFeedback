import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from alignment_wrapper import (
    AlignmentConflictError,
    AlignmentWrapper,
    Microbatch,
    align_microbatches,
)


def mb(stages=(), valid=0, kind=None):
    return Microbatch(stages=tuple(stages), valid_elements=valid, kind=kind)


class AlignmentTestCase(unittest.TestCase):
    def assert_global_consistency(self, plan, groups):
        """Every replica's calls must be a subsequence of the fused order, and
        each group occurrence must be issued by every member exactly once."""
        members = {g: set(ms) for g, ms in groups.items()}
        # occurrence numbers in global_order are 1..T_g per group
        seen = {}
        for g, k in plan.global_order:
            seen[g] = seen.get(g, 0) + 1
            self.assertEqual(k, seen[g])
        for r, rp in enumerate(plan.replicas):
            # per-replica calls map to events in increasing global position
            occ = {}
            events = []
            for c in rp.calls:
                self.assertIn(r, members[c.group])
                occ[c.group] = occ.get(c.group, 0) + 1
                events.append((c.group, occ[c.group]))
            pos = 0
            for ev in events:
                while pos < len(plan.global_order) and plan.global_order[pos] != ev:
                    pos += 1
                self.assertLess(pos, len(plan.global_order),
                                f"replica {r} event {ev} not in global order")
                pos += 1
            # each member issued exactly T_g calls to each of its groups
            for g, ms in members.items():
                if r in ms:
                    self.assertEqual(occ.get(g, 0), seen.get(g, 0))
            # real calls keep their microbatch order
            real_idx = [c.microbatch_index for c in rp.calls if not c.padded]
            self.assertEqual(real_idx, sorted(real_idx))
            # padded calls come after all real calls
            padded_flags = [c.padded for c in rp.calls]
            self.assertEqual(padded_flags, sorted(padded_flags))


class TestNormalScenarios(AlignmentTestCase):
    def test_lockstep_equal_length_no_padding(self):
        groups = {"all": {0, 1}}
        seqs = [
            [mb(("all",), 3), mb(("all",), 5)],
            [mb(("all",), 4), mb(("all",), 6)],
        ]
        plan = align_microbatches(groups, seqs)
        self.assertEqual(plan.global_order, (("all", 1), ("all", 2)))
        self.assertEqual(plan.replicas[0].valid_elements, 8)
        self.assertEqual(plan.replicas[1].valid_elements, 10)
        self.assertEqual(plan.total_valid_elements, 18)
        for rp in plan.replicas:
            self.assertEqual(len(rp.calls), 2)
            self.assertEqual(rp.padded_calls, ())
            self.assertTrue(all(s.kind == "real" for s in rp.steps))
        self.assertEqual(plan.rounds, 2)
        self.assert_global_consistency(plan, groups)

    def test_variable_length_pads_exhausted_replica(self):
        groups = {"all": {0, 1}}
        seqs = [
            [mb(("all",), 3)],
            [mb(("all",), 4), mb(("all",), 6), mb(("all",), 8)],
        ]
        plan = align_microbatches(groups, seqs)
        r0, r1 = plan.replicas
        self.assertEqual(len(r0.real_calls), 1)
        self.assertEqual(len(r0.padded_calls), 2)
        self.assertEqual([c.group for c in r0.calls], ["all"] * 3)
        self.assertEqual(r0.valid_elements, 3)   # padding adds nothing
        self.assertEqual(r1.valid_elements, 18)
        self.assertEqual(r1.padded_calls, ())
        self.assertEqual(plan.global_order,
                         (("all", 1), ("all", 2), ("all", 3)))
        # exhausted replica gets empty steps and stays for all 3 rounds
        kinds = [s.kind for s in r0.steps]
        self.assertEqual(kinds, ["real", "empty", "empty"])
        self.assertEqual(plan.rounds, 3)
        for round_steps in plan.iter_rounds():
            self.assertIsNotNone(round_steps[0])
            self.assertIsNotNone(round_steps[1])
        self.assert_global_consistency(plan, groups)

    def test_multi_stage_microbatches_match_by_occurrence(self):
        groups = {"all": {0, 1}}
        seqs = [
            [mb(("all", "all"), 2), mb(("all", "all"), 2)],
            [mb(("all", "all"), 7)],
        ]
        plan = align_microbatches(groups, seqs)
        self.assertEqual(
            plan.global_order,
            (("all", 1), ("all", 2), ("all", 3), ("all", 4)),
        )
        r1 = plan.replicas[1]
        self.assertEqual(len(r1.real_calls), 2)
        self.assertEqual(len(r1.padded_calls), 2)
        self.assertEqual(r1.valid_elements, 7)
        self.assert_global_consistency(plan, groups)

    def test_stageless_microbatch_counts_valid_elements(self):
        groups = {"all": {0, 1}}
        seqs = [[mb((), 7)], [mb(("all",), 3)]]
        plan = align_microbatches(groups, seqs)
        r0 = plan.replicas[0]
        self.assertEqual(r0.valid_elements, 7)
        # replica 0 is a member of "all" and must pad the missing occurrence
        self.assertEqual(len(r0.padded_calls), 1)
        self.assert_global_consistency(plan, groups)


class TestEmptyInputs(AlignmentTestCase):
    def test_empty_replica_does_not_leave_early(self):
        groups = {"all": {0, 1}}
        seqs = [[], [mb(("all",), 2), mb(("all",), 4)]]
        plan = align_microbatches(groups, seqs)
        r0, r1 = plan.replicas
        self.assertEqual(r0.valid_elements, 0)
        self.assertEqual(r0.real_calls, ())
        self.assertEqual(len(r0.padded_calls), 2)
        self.assertTrue(all(s.kind == "empty" for s in r0.steps))
        self.assertEqual(plan.rounds, 2)
        # the empty replica is present in every round until all finish
        rounds = list(plan.iter_rounds())
        self.assertEqual(len(rounds), 2)
        for step0, step1 in rounds:
            self.assertIsNotNone(step0)
            self.assertIsNotNone(step1)
        self.assert_global_consistency(plan, groups)

    def test_all_replicas_empty(self):
        groups = {"all": {0, 1}}
        plan = align_microbatches(groups, [[], []])
        self.assertEqual(plan.global_order, ())
        self.assertEqual(plan.rounds, 0)
        self.assertEqual(plan.total_valid_elements, 0)
        self.assertEqual(list(plan.iter_rounds()), [])
        for rp in plan.replicas:
            self.assertEqual(rp.calls, ())
            self.assertEqual(rp.valid_elements, 0)

    def test_zero_replicas(self):
        plan = align_microbatches({}, [])
        self.assertEqual(plan.replicas, ())
        self.assertEqual(plan.rounds, 0)


class TestInterleaving(AlignmentTestCase):
    def test_disjoint_groups_may_interleave(self):
        groups = {"g1": {0, 1}, "g2": {2, 3}}
        seqs = [
            [mb(("g1",), 1)],
            [mb(("g1",), 2)],
            [mb(("g2",), 3), mb(("g2",), 4)],
            [mb(("g2",), 5), mb(("g2",), 6)],
        ]
        plan = align_microbatches(groups, seqs)
        # disjoint groups never force padding on each other
        for rp in plan.replicas:
            self.assertEqual(rp.padded_calls, ())
        self.assertEqual([rp.valid_elements for rp in plan.replicas],
                         [1, 2, 7, 11])
        g1_events = [e for e in plan.global_order if e[0] == "g1"]
        g2_events = [e for e in plan.global_order if e[0] == "g2"]
        self.assertEqual(g1_events, [("g1", 1)])
        self.assertEqual(g2_events, [("g2", 1), ("g2", 2)])
        self.assert_global_consistency(plan, groups)

    def test_shared_member_groups_keep_consistent_order(self):
        groups = {"ga": {0, 1}, "gb": {1, 2}}
        seqs = [
            [mb(("ga",), 1)],
            [mb(("ga",), 2), mb(("gb",), 3)],
            [mb(("gb",), 4)],
        ]
        plan = align_microbatches(groups, seqs)
        # replica 1 calls ga before gb, so the fused order must respect that
        self.assertEqual(plan.global_order, (("ga", 1), ("gb", 1)))
        for rp in plan.replicas:
            self.assertEqual(rp.padded_calls, ())
        self.assert_global_consistency(plan, groups)

    def test_shared_member_chain_three_groups(self):
        groups = {"ga": {0, 1}, "gb": {1, 2}, "gc": {2, 3}}
        seqs = [
            [mb(("ga",), 1)],
            [mb(("ga",), 1), mb(("gb",), 1)],
            [mb(("gb",), 1), mb(("gc",), 1)],
            [mb(("gc",), 1)],
        ]
        plan = align_microbatches(groups, seqs)
        self.assertEqual(plan.global_order,
                         (("ga", 1), ("gb", 1), ("gc", 1)))
        self.assert_global_consistency(plan, groups)


class TestConflicts(AlignmentTestCase):
    def test_inverted_order_two_groups_reports_both(self):
        groups = {"ga": {0, 1}, "gb": {0, 1}}
        seqs = [
            [mb(("ga", "gb"), 1)],
            [mb(("gb", "ga"), 1)],
        ]
        with self.assertRaises(AlignmentConflictError) as ctx:
            align_microbatches(groups, seqs)
        self.assertEqual(ctx.exception.groups, ("ga", "gb"))
        self.assertIn("ga", str(ctx.exception))
        self.assertIn("gb", str(ctx.exception))

    def test_cycle_across_three_groups_reports_all(self):
        groups = {"ga": {0, 1}, "gb": {0, 1}, "gc": {0, 1}}
        seqs = [
            [mb(("ga", "gb", "gc"), 1)],
            [mb(("gc", "gb", "ga"), 1)],
        ]
        with self.assertRaises(AlignmentConflictError) as ctx:
            align_microbatches(groups, seqs)
        self.assertEqual(ctx.exception.groups, ("ga", "gb", "gc"))

    def test_conflict_forced_by_padding_reports_groups(self):
        # replica 0 is exhausted after one "ga" call; its required "gb" pad
        # would have to come after "ga", but replica 1 calls "gb" before "ga".
        groups = {"ga": {0, 1}, "gb": {0, 1}}
        seqs = [
            [mb(("ga",), 1)],
            [mb(("gb",), 1), mb(("ga",), 1)],
        ]
        with self.assertRaises(AlignmentConflictError) as ctx:
            align_microbatches(groups, seqs)
        self.assertEqual(ctx.exception.groups, ("ga", "gb"))

    def test_disjoint_groups_never_conflict(self):
        # same "inverted" pattern but on disjoint member sets: no constraint
        groups = {"ga": {0, 1}, "gb": {2, 3}}
        seqs = [
            [mb(("ga",), 1)],
            [mb(("ga",), 1)],
            [mb(("gb",), 1)],
            [mb(("gb",), 1)],
        ]
        plan = align_microbatches(groups, seqs)  # must not raise
        self.assert_global_consistency(plan, groups)


class TestWrapperAndInputs(AlignmentTestCase):
    def test_wrapper_accepts_generators_and_iterates(self):
        groups = {"all": {0, 1}}
        seqs = [
            (mb(("all",), v) for v in (1, 2)),
            (mb(("all",), v) for v in (3, 4, 5)),
        ]
        wrapper = AlignmentWrapper(groups, seqs)
        rounds = list(wrapper)
        self.assertEqual(len(rounds), 3)
        plan = wrapper.plan()
        self.assertIs(plan, wrapper.plan())  # cached
        self.assertEqual(plan.replicas[0].valid_elements, 3)
        self.assertEqual(plan.replicas[1].valid_elements, 12)
        self.assertEqual(len(plan.replicas[0].padded_calls), 1)
        self.assert_global_consistency(plan, groups)

    def test_unknown_group_rejected(self):
        with self.assertRaises(ValueError):
            align_microbatches({"all": {0, 1}}, [[mb(("nope",), 1)], []])

    def test_non_member_call_rejected(self):
        with self.assertRaises(ValueError):
            align_microbatches({"g": {1}}, [[mb(("g",), 1)], [mb(("g",), 1)]])

    def test_invalid_member_index_rejected(self):
        with self.assertRaises(ValueError):
            align_microbatches({"g": {0, 5}}, [[mb(("g",), 1)]])

    def test_negative_valid_elements_rejected(self):
        with self.assertRaises(ValueError):
            align_microbatches({"all": {0, 1}},
                               [[mb(("all",), -1)], [mb(("all",), 1)]])

    def test_non_microbatch_rejected(self):
        with self.assertRaises(TypeError):
            align_microbatches({"all": {0, 1}}, [[("all",)], [mb(("all",), 1)]])


if __name__ == "__main__":
    unittest.main()
