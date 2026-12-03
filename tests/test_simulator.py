"""模拟器独立校验能力测试：故意构造违规操作，必须被拦下。"""

import unittest

from mpk import simulate, prepare, SafetyViolation


def full_regs(threads, mapping):
    out = {}
    for t in threads:
        row = dict(mapping.get(t, {}))
        for k in range(4):
            row.setdefault(k, "N")
        out[t] = row
    return out


class TestSimulatorGuards(unittest.TestCase):
    def setUp(self):
        # 初始 R，目标 N：允许集合只有 {R, N}，出现 W 即违规
        self.spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "N"}}},
        }
        self.prep = prepare(self.spec)

    def test_permission_outside_union_rejected(self):
        bad = [{"op": "set_register", "thread": "t0", "key": 0, "perm": "W"}]
        with self.assertRaises(SafetyViolation):
            simulate(self.prep, bad)

    def test_swap_without_relaxing_key_rejected(self):
        # 键 1 初始为 N，页组直接换过去会让持续...这里先验证并集：
        # 初始 R、目标 N，允许 {R,N}，键1 为 N 仍在并集内，因此构造一个
        # 真正违规：把键 1 设成 W 再换过去
        bad = [
            {"op": "set_register", "thread": "t0", "key": 1, "perm": "W"},
            {"op": "swap_key", "group": "g0", "old_key": 0, "new_key": 1},
        ]
        with self.assertRaises(SafetyViolation):
            simulate(self.prep, bad)

    def test_cr_violation_mid_flight_rejected(self):
        spec = dict(self.spec)
        spec["require_read"] = {"pairs": [("t0", "g0")]}
        prep = prepare(spec)
        # 目标 N 与持续可读冲突，规划器会拒绝；这里直接喂一个中途置 N
        # 的操作，模拟器应在该快照上报持续可读违规
        bad = [{"op": "set_register", "thread": "t0", "key": 0, "perm": "N"}]
        with self.assertRaises(SafetyViolation):
            simulate(prep, bad)

    def test_wrong_old_key_rejected(self):
        bad = [{"op": "swap_key", "group": "g0", "old_key": 2, "new_key": 1}]
        with self.assertRaises(SafetyViolation):
            simulate(self.prep, bad)

    def test_pinned_swap_rejected(self):
        spec = dict(self.spec)
        spec["pinned_groups"] = ["g0"]
        prep = prepare(spec)
        # 先把键 1 调到允许集合内的 N，再试图换钉住页组
        bad = [
            {"op": "set_register", "thread": "t0", "key": 1, "perm": "N"},
            {"op": "swap_key", "group": "g0", "old_key": 0, "new_key": 1},
        ]
        with self.assertRaises(SafetyViolation):
            simulate(prep, bad)

    def test_unknown_operation_rejected(self):
        with self.assertRaises(SafetyViolation):
            simulate(self.prep, [{"op": "format_disk"}])

    def test_final_mismatch_rejected(self):
        # 全程安全（R->N 在并集内），但终态停在 R，未达成目标 N
        ops = [{"op": "set_register", "thread": "t0", "key": 0, "perm": "R"}]
        with self.assertRaises(SafetyViolation):
            simulate(self.prep, ops)

    def test_safe_sequence_accepted(self):
        ops = [{"op": "set_register", "thread": "t0", "key": 0, "perm": "N"}]
        result = simulate(self.prep, ops)
        self.assertTrue(result["target_ok"])
        self.assertEqual(len(result["steps"]), 2)
        self.assertEqual(result["initial"]["effective"]["t0|g0"], "R")
        self.assertEqual(result["final"]["effective"]["t0|g0"], "N")


if __name__ == "__main__":
    unittest.main()
