"""输入校验、公开 API 形态与 from_dict 往返。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from broadcast_planner import (
    MAX_TERMINALS,
    BroadcastProblem,
    ProblemValidationError,
    TerminalSpec,
    VersionSpec,
    plan_broadcast,
    solve,
)


def good_versions():
    return {"v": VersionSpec("v", 8, 16, (64, 128), max_slots=8)}


class TestValidation(unittest.TestCase):
    def test_unknown_version_reference_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["missing"])],
            versions=good_versions(),
        )
        with self.assertRaises(ProblemValidationError):
            solve(p)

    def test_duplicate_terminal_ids_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"]), TerminalSpec(1, ["v"])],
            versions=good_versions(),
        )
        with self.assertRaises(ProblemValidationError):
            plan_broadcast(p)

    def test_conflict_with_unknown_terminal_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"])],
            versions=good_versions(),
            conflict_pairs=[(1, 99)],
        )
        with self.assertRaises(ProblemValidationError):
            solve(p)

    def test_self_conflict_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"])],
            versions=good_versions(),
            conflict_pairs=[(1, 1)],
        )
        with self.assertRaises(ProblemValidationError):
            solve(p)

    def test_more_than_16_terminals_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in range(17)],
            versions=good_versions(),
        )
        with self.assertRaises(ProblemValidationError):
            solve(p)
        self.assertEqual(MAX_TERMINALS, 16)

    def test_exactly_16_terminals_accepted(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in range(16)],
            versions={"v": VersionSpec("v", 0, 1, (64, 128, 256), max_slots=16)},
        )
        result = solve(p)
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")

    def test_bad_version_parameters_rejected(self):
        cases = [
            VersionSpec("v", -1, 1, (64,), 4),    # 负头长
            VersionSpec("v", 1, -1, (64,), 4),    # 负槽成本
            VersionSpec("v", 1, 1, (), 4),        # 空档位
            VersionSpec("v", 1, 1, (0, 64), 4),   # 非正档位
            VersionSpec("v", 1, 1, (64,), 0),     # max_slots=0
        ]
        for spec in cases:
            p = BroadcastProblem(
                terminals=[TerminalSpec(1, ["v"])],
                versions={"v": spec},
            )
            with self.assertRaises(ProblemValidationError, msg=f"spec={spec}"):
                solve(p)

    def test_bad_max_packets_rejected(self):
        for bad in (0, -3, "two"):
            p = BroadcastProblem(
                terminals=[TerminalSpec(1, ["v"])],
                versions=good_versions(),
                max_packets=bad,
            )
            with self.assertRaises(ProblemValidationError):
                solve(p)

    def test_bad_tie_break_rejected(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"])],
            versions=good_versions(),
            tie_break="magic",
        )
        with self.assertRaises(ProblemValidationError):
            solve(p)

    def test_terminal_tuple_form_accepted(self):
        p = BroadcastProblem(
            terminals=[(1, ["v"]), (2, ["v"])],
            versions=good_versions(),
        )
        plan = plan_broadcast(p)
        self.assertEqual(plan.packet_count, 1)
        self.assertEqual(plan.total_bytes, 64)  # need 8+16*2=40 -> 64

    def test_from_dict_round_trip(self):
        data = {
            "terminals": [
                {"id": 1, "supported_versions": ["v1"]},
                [2, ["v1", "v2"]],
            ],
            "versions": {
                "v1": {"header_len": 16, "slot_cost": 32, "tiers": [128, 256], "max_slots": 8},
                "v2": VersionSpec("v2", 4, 4, [64], 4),
            },
            "conflict_pairs": [[1, 2]],
            "max_packets": 2,
            "tie_break": "blocks",
        }
        problem = BroadcastProblem.from_dict(data)
        result = solve(problem)
        # 冲突对 (1,2) 迫使两台分包；max_packets=2 恰好可行
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")
        plan = result.plan
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(plan.tie_break, "blocks")

    def test_from_dict_accepts_plain_mapping_versions(self):
        data = {
            "terminals": [{"id": 9, "supported_versions": ["w"]}],
            "versions": {"w": {"header_len": 0, "slot_cost": 5, "tiers": [32], "max_slots": 2}},
        }
        plan = plan_broadcast(BroadcastProblem.from_dict(data))
        self.assertEqual(plan.total_bytes, 32)


if __name__ == "__main__":
    unittest.main()
