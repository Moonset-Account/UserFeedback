"""题面要求的边界、输入校验、环与顺序无关性、示例文件与 CLI 测试。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ringplanner import (  # noqa: E402
    CandidateLimitExceeded,
    PlanSpecError,
    load_spec,
    plan,
    replay_plan,
    spec_from_dict,
)


def base_spec(**overrides):
    d = {
        "name": "boundary",
        "n_slots": 4,
        "input": "ct",
        "rotation_keys": [{"name": "P1", "shift": 1}],
        "productions": [
            {"id": "m0", "target": "k0", "op": "mask", "refs": ["ct"],
             "mask": [1, 0, 0, 0]},
        ],
        "outputs": [
            {"target": "k0", "slot": 0, "coefficients": [1, 0, 0, 0]},
        ],
    }
    d.update(overrides)
    return d


class TestSingleSlotRing(unittest.TestCase):
    def test_n1_identity_goal_needs_zero_steps_zero_rotation(self):
        spec = spec_from_dict({
            "name": "n1",
            "n_slots": 1,
            "input": "ct",
            "rotation_keys": [{"name": "K0", "shift": 0}],
            "productions": [],
            "outputs": [{"target": "ct", "slot": 0, "coefficients": [1]}],
        })
        result = plan(spec)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.best.steps, ())
        self.assertEqual(result.best.cost_rotations, 0)
        rep = replay_plan(result.best, [42])
        self.assertTrue(rep.ok)
        self.assertEqual(rep.env["ct"][0], 42)

    def test_n1_zero_sum_prefers_free_mask_over_rotation_alternative(self):
        spec = spec_from_dict({
            "name": "n1-zero",
            "n_slots": 1,
            "input": "ct",
            "rotation_keys": [{"name": "K0", "shift": 0}],
            "productions": [
                {"id": "mask_zero_a", "target": "z", "op": "mask",
                 "refs": ["ct"], "mask": [0]},
                {"id": "rot_id", "target": "z", "op": "rotate",
                 "refs": ["ct"], "key": "K0"},
                {"id": "mask_zero_b", "target": "z", "op": "mask",
                 "refs": ["ct"], "mask": [0]},
            ],
            "outputs": [{"target": "z", "slot": 0, "coefficients": [0]}],
        })
        result = plan(spec)
        self.assertTrue(result.ok, result.reason)
        # 两个零代价掩码实现都合法；确定性 tie-break 选候选序最前者。
        self.assertEqual(result.best.cost_rotations, 0)
        self.assertEqual(result.best.ordered_ids, ("mask_zero_a",))
        rep = replay_plan(result.best, [12345])
        self.assertTrue(rep.ok)
        self.assertEqual(rep.env["z"][0], 0)
        # 恒等轮换实现符号上仍是 x0，不可能满足零和。
        self.assertNotIn("rot_id", result.best.ordered_ids)


class TestCandidateLimit(unittest.TestCase):
    def _spec_with_n_productions(self, n):
        prods = []
        for i in range(n):
            prods.append({
                "id": f"m{i}", "target": f"t{i}", "op": "mask",
                "refs": ["ct"], "mask": [1, 0],
            })
        return spec_from_dict({
            "name": f"limit-{n}", "n_slots": 2, "input": "ct",
            "rotation_keys": [],
            "productions": prods,
            "outputs": [{"target": "t0", "slot": 0, "coefficients": [1, 0]}],
        })

    def test_exactly_twelve_candidates_accepted(self):
        spec = self._spec_with_n_productions(12)
        result = plan(spec)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.configs_evaluated, 2 ** 12)
        self.assertEqual(result.best.cost_rotations, 0)
        self.assertEqual(result.best.ordered_ids, ("m0",))

    def test_thirteen_candidates_rejected(self):
        spec = self._spec_with_n_productions(13)
        with self.assertRaises(CandidateLimitExceeded):
            plan(spec)

    def test_custom_limit(self):
        spec = self._spec_with_n_productions(3)
        with self.assertRaises(CandidateLimitExceeded):
            plan(spec, max_candidate_items=2)


class TestSpecValidation(unittest.TestCase):
    def test_basic_valid_spec_loads(self):
        spec = spec_from_dict(base_spec())
        self.assertEqual(spec.n_slots, 4)
        self.assertEqual(len(spec.outputs), 1)

    def test_n_slots_must_be_positive(self):
        with self.assertRaises(PlanSpecError):
            spec_from_dict(base_spec(n_slots=0))

    def test_unknown_rotation_key_rejected(self):
        d = base_spec()
        d["productions"][0] = {
            "id": "r0", "target": "k0", "op": "rotate",
            "refs": ["ct"], "key": "UNAUTHORIZED",
        }
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_shift_must_match_authorized_key(self):
        d = base_spec()
        d["productions"] = [{
            "id": "r0", "target": "k0", "op": "rotate",
            "refs": ["ct"], "key": "P1", "shift": 2,
        }]
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_mask_length_and_binary(self):
        with self.assertRaises(PlanSpecError):
            spec_from_dict(base_spec(productions=[{
                "id": "m", "target": "k", "op": "mask",
                "refs": ["ct"], "mask": [1, 0, 0],  # 长度应为 4
            }]))
        with self.assertRaises(PlanSpecError):
            spec_from_dict(base_spec(productions=[{
                "id": "m", "target": "k", "op": "mask",
                "refs": ["ct"], "mask": [1, 2, 0, 0],
            }]))

    def test_ref_to_undefined_name_rejected(self):
        d = base_spec()
        d["productions"][0]["refs"] = ["ghost"]
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_output_slot_out_of_range(self):
        d = base_spec(outputs=[
            {"target": "k0", "slot": 4, "coefficients": [1, 0, 0, 0]},
        ])
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_coefficient_length_mismatch(self):
        d = base_spec(outputs=[
            {"target": "k0", "slot": 0, "coefficients": [1, 0, 0]},
        ])
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_duplicate_output_slot_rejected(self):
        d = base_spec(outputs=[
            {"target": "k0", "slot": 0, "coefficients": [1, 0, 0, 0]},
            {"target": "k0", "slot": 0, "coefficients": [0, 1, 0, 0]},
        ])
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_duplicate_production_id_rejected(self):
        d = base_spec(productions=[
            {"id": "m0", "target": "k0", "op": "mask", "refs": ["ct"],
             "mask": [1, 0, 0, 0]},
            {"id": "m0", "target": "k1", "op": "mask", "refs": ["ct"],
             "mask": [0, 1, 0, 0]},
        ])
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_target_cannot_shadow_input(self):
        d = base_spec()
        d["productions"][0]["target"] = "ct"
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_empty_outputs_rejected(self):
        with self.assertRaises(PlanSpecError):
            spec_from_dict(base_spec(outputs=[]))

    def test_bad_op_rejected(self):
        d = base_spec()
        d["productions"][0]["op"] = "hack"
        with self.assertRaises(PlanSpecError):
            spec_from_dict(d)

    def test_load_spec_json_roundtrip_and_missing_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "spec.json"
            path.write_text(json.dumps(base_spec()), encoding="utf-8")
            spec = load_spec(path)
            self.assertEqual(spec.n_slots, 4)
            plan_json = json.dumps(plan(spec).best.to_dict(), ensure_ascii=False)
            self.assertIn("cost_rotations", plan_json)
        with self.assertRaises(PlanSpecError):
            load_spec(Path("/nonexistent/ringplanner-spec.json"))

    def test_malformed_json_file_wrapped(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(PlanSpecError):
                load_spec(path)


class TestCycleAndOrderIndependence(unittest.TestCase):
    def test_dependency_cycle_yields_no_plan_without_hanging(self):
        spec = spec_from_dict({
            "name": "cycle",
            "n_slots": 2,
            "input": "ct",
            "rotation_keys": [],
            "productions": [
                {"id": "pa", "target": "a", "op": "add", "refs": ["b", "ct"]},
                {"id": "pb", "target": "b", "op": "add", "refs": ["a", "ct"]},
            ],
            "outputs": [{"target": "a", "slot": 0, "coefficients": [1, 0]}],
        })
        result = plan(spec)
        self.assertFalse(result.ok)
        self.assertIsNone(result.best)
        self.assertGreaterEqual(result.configs_cyclic, 1)
        self.assertIsNotNone(result.reason)

    def test_candidate_list_order_does_not_change_optimal_cost_or_choice(self):
        from ringplanner.scenarios import sharing_spec

        spec_a = sharing_spec()
        d = spec_a.to_dict()
        d["productions"] = list(reversed(d["productions"]))
        spec_b = spec_from_dict(d)

        ra = plan(spec_a)
        rb = plan(spec_b)
        self.assertTrue(ra.ok and rb.ok)
        self.assertEqual(ra.best.cost_rotations, rb.best.cost_rotations, 2)
        # 所选实现集合相同（拓扑顺序允许因候选编号 tie-break 而不同）。
        self.assertEqual(
            set(ra.best.ordered_ids), set(rb.best.ordered_ids)
        )
        # 乱序规格的计划仍可复算通过。
        rep = replay_plan(rb.best, [100, 200, 300, 400])
        self.assertTrue(rep.ok)


class TestExampleFileAndCli(unittest.TestCase):
    def test_example_spec_file_plans_to_four_rotations(self):
        spec = load_spec(ROOT / "examples" / "spec_group_sum.json")
        result = plan(spec)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.best.cost_rotations, 4)
        rep = replay_plan(result.best, [10, 20, 30, 40, 50, 60, 70, 80])
        self.assertTrue(rep.ok)

    def test_cli_demo_runs_and_passes(self):
        proc = subprocess.run(
            [sys.executable, "-m", "ringplanner.cli", "demo"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("最优轮换次数=4", proc.stdout)
        self.assertIn("最优轮换次数=2", proc.stdout)
        self.assertIn("CLI 内置场景演示全部通过", proc.stdout)

    def test_cli_plan_writes_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "plan.json"
            proc = subprocess.run(
                [sys.executable, "-m", "ringplanner.cli", "plan",
                 str(ROOT / "examples" / "spec_group_sum.json"),
                 "--out", str(out)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["cost_rotations"], 4)
            self.assertEqual(len(payload["sequence"]), 11)

    def test_cli_bad_spec_returns_exit_2(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps({"n_slots": 0}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "ringplanner.cli", "plan", str(bad)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("规格错误", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
