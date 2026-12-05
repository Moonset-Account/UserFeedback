"""The mandated same-minute ordering (receipt before escalation), backup
gating by absence of receipt, and multi-escalation interleavings."""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_eval as ce  # noqa: E402

ROLES = ("主责", "独立复核")
F = Fraction


def tie_scenario(a_delay):
    """A is primary (delay distribution/value); B is the reviewer backup
    contacted only by the minute-2 escalation watching A."""
    plan = {
        "name": "tie",
        "rounds": [
            {"name": "r1", "at": 0, "contacts": ["A"]},
            {"name": "esc", "at": 2, "contacts": ["B"],
             "backup": {"watch": ["A"]}},
        ],
    }
    members = {"A": ["主责"], "B": ["独立复核"]}
    if isinstance(a_delay, dict):
        delays = {"A": a_delay, "B": {"0": "1"}}
    else:
        delays = {"A": {"0": "1"} if a_delay == 0 else {str(a_delay): "1"},
                  "B": {"0": "1"}}
    return ce.build_scenario(plan, members, delays, required_roles=ROLES)


class TestReceiptBeforeEscalation(unittest.TestCase):
    def test_probabilistic_tie_golden_curve(self):
        # A draws delay 2 (1/2) -> receipt exactly at escalation minute 2,
        # so the receipt is processed first and B is never called: failure.
        # A draws delay 3 (1/2) -> escalation fires at 2, B (zero delay) is
        # receipt at 2; A arrives at 3 -> assembly at minute 3.
        scn = tie_scenario({"2": "1/2", "3": "1/2"})
        dp = ce.evaluate(scn, method="dp")
        en = ce.evaluate(scn, method="enumerate")
        self.assertEqual(dp.cumulative, en.cumulative)
        for t in range(0, 3):
            self.assertEqual(dp.cumulative[t], F(0), f"t={t}")
        self.assertEqual(dp.cumulative[3], F(1, 2))
        for t in range(3, 11):
            self.assertEqual(dp.cumulative[t], F(1, 2))
        self.assertEqual(dp.pmf[3], F(1, 2))
        self.assertEqual(dp.pmf["none"], F(1, 2))

    def test_deterministic_receipt_at_trigger_minute_suppresses_backup(self):
        scn = tie_scenario(2)
        # Explicit resolved world: A's receipt is due at minute 2.
        minute = ce.simulate_world(scn, tripped={}, delay_draws={"A": 2, "B": 0})
        self.assertIsNone(minute)  # backup suppressed; B never contacted

    def test_receipt_one_minute_before_trigger_suppresses(self):
        scn = tie_scenario(1)
        minute = ce.simulate_world(scn, tripped={}, delay_draws={"A": 1, "B": 0})
        self.assertIsNone(minute)

    def test_receipt_one_minute_after_trigger_fires_backup(self):
        scn = tie_scenario(3)
        minute = ce.simulate_world(scn, tripped={}, delay_draws={"A": 3, "B": 0})
        # B responds at minute 2 (backup call, zero delay); A at minute 3.
        self.assertEqual(minute, 3)

    def test_without_receipt_backup_call_itself_completes_same_minute(self):
        # A delay 3; backup contacts B with delay 0 -> reviewer receipt at
        # the escalation minute; assembly waits for A at minute 3.  Mirror
        # with A unreachable via a tripped switch so only B can be the
        # reviewer and C... here B is reviewer; add primary backup C? The
        # tie scenario's backup contacts the REVIEWER B while A is primary;
        # the backup cannot replace A.  This test instead checks a primary
        # backup completing at the escalation minute.
        plan = {
            "name": "p",
            "rounds": [
                {"name": "r1", "at": 0, "contacts": ["A"]},
                {"name": "esc", "at": 2, "contacts": ["C"],
                 "backup": {"watch": ["A"]}},
                {"name": "rb", "at": 0, "contacts": ["B"]},
            ],
        }
        members = {"A": ["主责"], "C": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"3": "1"}, "C": {"0": "1"}, "B": {"0": "1"}}
        scn = ce.build_scenario(plan, members, delays, required_roles=ROLES)
        minute = ce.simulate_world(scn, tripped={}, delay_draws={"A": 3, "C": 0, "B": 0})
        self.assertEqual(minute, 2)  # C (primary backup) + B at minute 2


class TestInterleavedEscalations(unittest.TestCase):
    def _dual(self, delay_a, delay_b):
        plan = {
            "name": "dual",
            "rounds": [
                {"name": "r0", "at": 0, "contacts": ["A", "B"]},
                {"name": "bA", "at": 3, "contacts": ["C"],
                 "backup": {"watch": ["A"]}},
                {"name": "bB", "at": 3, "contacts": ["D"],
                 "backup": {"watch": ["B"]}},
            ],
        }
        members = {
            "A": ["主责"], "C": ["主责"],
            "B": ["独立复核"], "D": ["独立复核"],
        }
        delays = {
            "A": {str(delay_a): "1"},
            "B": {str(delay_b): "1"},
            "C": {"0": "1"}, "D": {"0": "1"},
        }
        return ce.build_scenario(plan, members, delays, required_roles=ROLES)

    def test_both_receipts_at_escalation_minute_block_both_backups(self):
        scn = self._dual(3, 3)
        minute = ce.simulate_world(
            scn, tripped={}, delay_draws={"A": 3, "B": 3, "C": 0, "D": 0}
        )
        self.assertEqual(minute, 3)  # A+B complete at 3; C,D never called

    def test_one_tie_one_late_mixed_escalation(self):
        scn = self._dual(4, 3)
        minute = ce.simulate_world(
            scn, tripped={}, delay_draws={"A": 4, "B": 3, "C": 0, "D": 0}
        )
        # B's minute-3 receipt blocks bB; A late -> bA fires -> C at 3.
        self.assertEqual(minute, 3)

    def test_probabilistic_mixed_branches_both_succeed_at_minute_three(self):
        plan = {
            "name": "dual-rand",
            "rounds": [
                {"name": "r0", "at": 0, "contacts": ["A", "B"]},
                {"name": "bA", "at": 3, "contacts": ["C"],
                 "backup": {"watch": ["A"]}},
                {"name": "bB", "at": 3, "contacts": ["D"],
                 "backup": {"watch": ["B"]}},
            ],
        }
        members = {
            "A": ["主责"], "C": ["主责"],
            "B": ["独立复核"], "D": ["独立复核"],
        }
        delays = {
            "A": {"3": "1/2", "4": "1/2"},
            "B": {"3": "1"},
            "C": {"0": "1"}, "D": {"0": "1"},
        }
        scn = ce.build_scenario(plan, members, delays, required_roles=ROLES)
        res = ce.evaluate(scn, method="enumerate")
        self.assertEqual(res.cumulative[2], F(0))
        self.assertEqual(res.cumulative[3], F(1))
        self.assertEqual(res.no_success_probability, F(0))

    def test_chain_of_backups(self):
        # b1 at minute 2 watches A and calls primary backup C whose delay is
        # 3 (receipt at 5); b2 at minute 4 watches C and calls E at minute 4
        # with zero delay -> primary secured at 4 via E, reviewer B at 0.
        plan = {
            "name": "chain",
            "rounds": [
                {"name": "r0", "at": 0, "contacts": ["A", "B"]},
                {"name": "b1", "at": 2, "contacts": ["C"],
                 "backup": {"watch": ["A"]}},
                {"name": "b2", "at": 4, "contacts": ["E"],
                 "backup": {"watch": ["C"]}},
            ],
        }
        members = {
            "A": ["主责"], "C": ["主责"], "E": ["主责"],
            "B": ["独立复核"],
        }
        delays = {"A": {"9": "1"}, "C": {"3": "1"}, "E": {"0": "1"}, "B": {"0": "1"}}
        scn = ce.build_scenario(plan, members, delays, required_roles=ROLES)
        minute = ce.simulate_world(
            scn, tripped={},
            delay_draws={"A": 9, "C": 3, "E": 0, "B": 0},
        )
        # A never receipts within horizon (0+9=9 <= 10 actually at t9; but
        # b2's E secures primary at t4 first).
        self.assertEqual(minute, 4)


class TestSwitchAndOrderingInteraction(unittest.TestCase):
    def test_tripped_switch_makes_watched_person_missing_and_backup_uses_healthy_path(self):
        # S_main blocks A's only call at 0; backup at 2 calls C via a
        # different switch S_back (healthy in this resolved world).
        plan = {
            "name": "sw",
            "rounds": [
                {"name": "r0", "at": 0, "contacts": ["A", "B"]},
                {"name": "bA", "at": 2, "contacts": ["C"],
                 "backup": {"watch": ["A"]}},
            ],
        }
        members = {"A": ["主责"], "C": ["主责"], "B": ["独立复核"]}
        delays = {"A": {"0": "1"}, "C": {"0": "1"}, "B": {"0": "1"}}
        switches = [
            {"id": "S_main", "fault_probability": "1/2", "affects": [["r0", "A"]]},
            {"id": "S_back", "fault_probability": "1/2", "affects": [["bA", "C"]]},
        ]
        scn = ce.build_scenario(plan, members, delays, switches, required_roles=ROLES)
        # World: main tripped, backup switch healthy -> C rescues at t2.
        minute = ce.simulate_world(
            scn, tripped={"S_main": True, "S_back": False},
            delay_draws={"A": 0, "C": 0, "B": 0},
        )
        self.assertEqual(minute, 2)
        # World: both tripped -> no primary at all.
        minute_none = ce.simulate_world(
            scn, tripped={"S_main": True, "S_back": True},
            delay_draws={"A": 0, "C": 0, "B": 0},
        )
        self.assertIsNone(minute_none)
        # Exact aggregate: success branches:
        #  S_main healthy (1/2): A ready t0 -> success t0 regardless of S_back.
        #  S_main tripped (1/2), S_back healthy (1/2): C at t2 -> success t2.
        #  both tripped (1/4): failure.
        res = ce.evaluate(scn, method="enumerate")
        self.assertEqual(res.cumulative[0], F(1, 2))
        self.assertEqual(res.cumulative[1], F(1, 2))
        self.assertEqual(res.cumulative[2], F(1, 2) + F(1, 4))  # 3/4
        self.assertEqual(res.cumulative[10], F(3, 4))
        self.assertEqual(res.pmf[2], F(1, 4))
        self.assertEqual(res.pmf["none"], F(1, 4))


if __name__ == "__main__":
    unittest.main(verbosity=2)
