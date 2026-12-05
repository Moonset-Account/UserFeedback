"""Hand-computed exact scenarios: baseline timing, roles, distinctness,
horizon truncation and shared-switch arithmetic."""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_eval as ce  # noqa: E402

ROLES = ("主责", "独立复核")
F = Fraction


def run_both(plan, members, delays=None, switches=(), **kw):
    """Evaluate with both exact engines and require identical curves."""
    kw.setdefault("required_roles", ROLES)
    dp = ce.evaluate_plan(plan, members, delays, switches, method="dp", **kw)
    en = ce.evaluate_plan(plan, members, delays, switches, method="enumerate", **kw)
    assert dp.cumulative == en.cumulative, (dp.cumulative, en.cumulative)
    assert dp.pmf == en.pmf, (dp.pmf, en.pmf)
    assert dp.total_weight == F(1) and en.total_weight == F(1)
    return dp, en


class TestBaselineTiming(unittest.TestCase):
    def test_zero_delay_pair_ready_at_minute_zero(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[0], F(1))
        for t in range(1, 11):
            self.assertEqual(res.cumulative[t], F(1))
        self.assertEqual(res.pmf[0], F(1))
        self.assertEqual(res.no_success_probability, F(0))
        self.assertEqual(res.outcome_count, 1)

    def test_fixed_delays_assembly_at_max_of_receipt_times(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"1": "1"}, "B": {"2": "1"}}
        res, _ = run_both(plan, members, delays)
        # A receipt at 1, B receipt at 2 -> the pair completes at minute 2.
        self.assertEqual(res.cumulative[0], F(0))
        self.assertEqual(res.cumulative[1], F(0))
        self.assertEqual(res.cumulative[2], F(1))
        self.assertEqual(res.cumulative[10], F(1))
        self.assertEqual(res.pmf[2], F(1))

    def test_role_labels_are_matched_by_slot_not_by_order(self):
        # The person tagged reviewer is contacted first and the primary-tagged
        # person has the longer delay; slot matching is orientation-free in
        # the sense that every slot assignment is tried.
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["B", "A"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"4": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[3], F(0))
        self.assertEqual(res.cumulative[4], F(1))

    def test_call_at_minute_ten_with_zero_delay_counts(self):
        plan = {"name": "p", "rounds": [
            {"name": "r0", "at": 0, "contacts": ["B"]},
            {"name": "r10", "at": 10, "contacts": ["A"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[9], F(0))  # A not called yet
        self.assertEqual(res.cumulative[10], F(1))


class TestDistinctPersonRule(unittest.TestCase):
    def test_one_person_holding_both_roles_is_not_two_guarantees(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["M"]},
            {"name": "r2", "at": 1, "contacts": ["M"]},
            {"name": "r3", "at": 2, "contacts": ["M"]},
        ]}
        members = {"M": ["主责", "独立复核"]}
        delays = {"M": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        for t in range(0, 11):
            self.assertEqual(res.cumulative[t], F(0), f"t={t}")
        self.assertEqual(res.no_success_probability, F(1))

    def test_two_distinct_people_with_wrong_roles_fail(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "C"]},
        ]}
        members = {"A": ["主责"], "C": ["主责"]}  # nobody can be reviewer
        delays = {"A": {"0": "1"}, "C": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[10], F(0))
        self.assertEqual(res.no_success_probability, F(1))

    def test_repeated_calls_to_same_person_do_not_double_count(self):
        # A is called twice and is the only primary; B is the reviewer once.
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
            {"name": "r2", "at": 3, "contacts": ["A"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[0], F(1))

    def test_delivery_basis_counts_first_successful_contact(self):
        # Under basis='delivery', mere successful call delivery assembles the
        # pair even before any receipt delay elapses.
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"5": "1"}, "B": {"5": "1"}}
        res = ce.evaluate_plan(
            plan, members, delays, required_roles=ROLES, basis="delivery", method="dp"
        )
        self.assertEqual(res.cumulative[0], F(1))


class TestHorizonBoundary(unittest.TestCase):
    def test_receipt_exactly_at_horizon_counts(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"10": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[9], F(0))
        self.assertEqual(res.cumulative[10], F(1))

    def test_receipt_after_horizon_does_not_count(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"11": "1"}, "B": {"0": "1"}}
        res, _ = run_both(plan, members, delays)
        self.assertEqual(res.cumulative[10], F(0))
        self.assertEqual(res.no_success_probability, F(1))

    def test_custom_horizon(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"2": "1"}, "B": {"0": "1"}}
        res = ce.evaluate_plan(
            plan, members, delays, required_roles=ROLES, horizon=1, method="dp"
        )
        self.assertEqual(res.horizon, 1)
        self.assertEqual(res.cumulative[1], F(0))


class TestSharedSwitchesExact(unittest.TestCase):
    def test_single_switch_blocks_only_its_calls(self):
        plan = {"name": "p", "rounds": [
            {"name": "rA", "at": 0, "contacts": ["A"]},
            {"name": "rB", "at": 0, "contacts": ["B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        switches = [{"id": "S", "fault_probability": "1/3",
                     "affects": [["rA", "A"]]}]
        res, _ = run_both(plan, members, delays, switches)
        # Pair assembled iff S is healthy: 2/3, already at minute 0.
        self.assertEqual(res.cumulative[0], F(2, 3))
        self.assertEqual(res.cumulative[10], F(2, 3))
        self.assertEqual(res.pmf["none"], F(1, 3))

    def test_shared_switch_persists_across_rounds(self):
        # Same switch guards A's call in round r1 (minute 0) and the redial
        # r2 (minute 2).  One persistent draw: tripped => both fail;
        # healthy => A's first delivery at 0 anchors its delay of 1.
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
            {"name": "r2", "at": 2, "contacts": ["A"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"1": "1"}, "B": {"0": "1"}}
        switches = [{"id": "P", "fault_probability": "1/2",
                     "affects": [["r1", "A"], ["r2", "A"]]}]
        res, _ = run_both(plan, members, delays, switches)
        self.assertEqual(res.cumulative[0], F(0))       # A responds at minute 1
        self.assertEqual(res.cumulative[1], F(1, 2))     # only the healthy branch
        self.assertEqual(res.cumulative[2], F(1, 2))     # redial cannot rescue a tripped switch
        self.assertEqual(res.cumulative[10], F(1, 2))
        self.assertEqual(res.pmf[1], F(1, 2))
        self.assertEqual(res.pmf["none"], F(1, 2))

    def test_two_independent_switches_multiply_exactly(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        switches = [
            {"id": "SA", "fault_probability": "1/3", "affects": [["r1", "A"]]},
            {"id": "SB", "fault_probability": "1/2", "affects": [["r1", "B"]]},
        ]
        res, _ = run_both(plan, members, delays, switches)
        self.assertEqual(res.cumulative[0], F(2, 3) * F(1, 2))  # == 1/3
        self.assertEqual(res.cumulative[0], F(1, 3))
        self.assertEqual(res.outcome_count, 4)  # 2 switch vectors x 1 delay vector

    def test_whole_round_selector(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        switches = [{"id": "ALL", "fault_probability": "1/2", "affects": ["r1"]}]
        res, _ = run_both(plan, members, delays, switches)
        self.assertEqual(res.cumulative[10], F(1, 2))

    def test_switch_probability_one_and_zero(self):
        plan = {"name": "p", "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        ]}
        members = {"A": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "B": {"0": "1"}}
        always_fault = [{"id": "X", "fault_probability": "1", "affects": ["r1"]}]
        res, en = run_both(plan, members, delays, always_fault)
        self.assertEqual(res.cumulative[10], F(0))
        self.assertEqual(en.outcome_count, 1)  # zero-weight switch branch pruned
        never_fault = [{"id": "Y", "fault_probability": "0", "affects": ["r1"]}]
        res2, _ = run_both(plan, members, delays, never_fault)
        self.assertEqual(res2.cumulative[0], F(1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
