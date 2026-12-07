import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from external_plan import InitialRun, plan_merges, recompute_plan
from external_plan.codec import DEFAULT_CODEC, rle_encoded_size
from external_plan.model import run_size

from _support import make_runs


class TestAuditDetectsTampering(unittest.TestCase):
    def test_mutated_write_bytes_flagged(self):
        runs = make_runs([{1: 10, 2: 1}, {2: 10, 3: 1}, {4: 7}])
        plan = plan_merges(runs, fan_in=2, temp_peak_bytes=500)
        report = recompute_plan(plan)
        self.assertTrue(report.ok, msg=report.errors)

        # Tamper with one recorded write byte on a frozen copy via dataclass
        # replacement (MergeStep is frozen; use object.__setattr__ is blocked
        # by frozen=True, so rebuild the plan-like object through to_dict? We
        # instead tamper the auditor's inputs by swapping codec sizes? Simpler:
        # build a corrupted ExecutionPlan using dataclasses.replace).
        import dataclasses

        bad_steps = list(plan.steps)
        s0 = bad_steps[0]
        bad_steps[0] = dataclasses.replace(s0, write_bytes=s0.write_bytes + 7)
        bad_plan = dataclasses.replace(plan, steps=tuple(bad_steps))
        bad_report = recompute_plan(bad_plan)
        self.assertFalse(bad_report.ok)
        self.assertTrue(any("write_bytes" in e for e in bad_report.errors))

    def test_live_order_violation_flagged(self):
        runs = make_runs([{i: 1 for i in range(3)} for _ in range(3)])
        plan = plan_merges(runs, fan_in=2)
        # Replay with a peak limit smaller than the plan's actual peak must fail.
        report = recompute_plan(plan, temp_peak_bytes=1)
        self.assertFalse(report.ok)
        self.assertTrue(any("exceeds peak" in e for e in report.errors))


class TestRandomizedStressProperties(unittest.TestCase):
    def test_many_synthetic_plans_audit_and_identity(self):
        rng = random.Random(20261208)
        for seed in range(24):
            rng2 = random.Random(seed * 97 + 13)
            n = rng2.randint(1, 8)
            pool_size = rng2.randint(3, 30)
            pool = list(range(pool_size))
            runs = []
            for _ in range(n):
                mode = rng2.random()
                if mode < 0.4:
                    # clustered/overlapping keys
                    cap = rng2.randint(1, pool_size)
                    keys = rng2.sample(pool[:cap], rng2.randint(1, min(6, cap)))
                elif mode < 0.7:
                    # sparse disjoint-ish
                    keys = rng2.sample(pool, rng2.randint(1, min(4, pool_size)))
                else:
                    keys = rng2.sample(pool, rng2.randint(2, min(12, pool_size)))
                runs.append({k: rng2.randint(1, 40) for k in keys})
            run_objs = make_runs(runs)
            fan_in = rng2.choice([2, 2, 3, 4, max(2, n)])
            fan_in = min(fan_in, n) if n >= 2 else 2

            t0 = sum(run_size(r) for r in run_objs)
            if seed % 3 == 0:
                peak = None
            elif seed % 3 == 1:
                peak = t0 + rng2.randint(0, 60)
            else:
                peak = t0 + rng2.randint(60, 400)

            with self.subTest(seed=seed, n=n, fan_in=fan_in, peak=peak):
                try:
                    plan = plan_merges(run_objs, fan_in=fan_in,
                                        temp_peak_bytes=peak)
                except Exception as exc:  # noqa: BLE001 - classify infeasible
                    from external_plan import InfeasiblePlanError
                    self.assertIsInstance(exc, InfeasiblePlanError)
                    continue

                report = recompute_plan(plan)
                self.assertTrue(report.ok, msg=f"seed {seed}: {report.errors}")

                # Determinism.
                again = plan_merges(run_objs, fan_in=fan_in,
                                    temp_peak_bytes=peak)
                self.assertEqual(again.total_bytes, plan.total_bytes)
                self.assertEqual(again.steps, plan.steps)

                # Cost identity: T0 + final write + 2 * intermediate writes.
                if not plan.trivial_single_run:
                    inter_writes = sum(
                        s.write_bytes for s in plan.steps
                        if s.kind == "intermediate"
                    )
                    final_write = plan.steps[-1].write_bytes
                    self.assertEqual(
                        plan.total_bytes,
                        plan.initial_temp_bytes + final_write
                        + 2 * inter_writes,
                    )
                    # Step arities and ordering invariants.
                    self.assertEqual(plan.steps[-1].kind, "final")
                    for s in plan.steps:
                        self.assertGreaterEqual(s.fan_in_used, 2)
                        self.assertLessEqual(s.fan_in_used, fan_in)
                        self.assertEqual(
                            s.temp_peak_bytes,
                            max(
                                s.live_before_bytes
                                + (0 if s.kind == "final" else s.write_bytes),
                                0,
                            ),
                        )
                    if peak is not None:
                        self.assertLessEqual(plan.peak_temp_bytes, peak)

                # Final counts are the exact additive union.
                expected: dict = {}
                for r in run_objs:
                    for k, v in r.counts.items():
                        expected[k] = expected.get(k, 0) + v
                self.assertEqual(plan.final_counts, expected)


class TestMaxTenRunsScale(unittest.TestCase):
    def _ten_runs(self, seed=1):
        rng = random.Random(seed)
        runs = []
        for _ in range(10):
            keys = rng.sample(range(0, 200), rng.randint(5, 30))
            runs.append(InitialRun(
                counts={k: rng.randint(1, 50) for k in keys},
                run_id=f"r{len(runs)}",
            ))
        return runs

    def test_ten_runs_wide_fanin_one_shot_is_optimal(self):
        runs = self._ten_runs()
        t0 = sum(run_size(r) for r in runs)
        sall = rle_encoded_size(
            {k: sum(r.counts.get(k, 0) for r in runs)
             for k in set().union(*(r.counts for r in runs))}
        )
        plan = plan_merges(runs, fan_in=10, temp_peak_bytes=t0)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].fan_in_used, 10)
        self.assertEqual(plan.total_bytes, t0 + sall)
        self.assertEqual(plan.peak_temp_bytes, t0)
        self.assertTrue(recompute_plan(plan).ok)

    def test_ten_runs_binary_full_chain_audits(self):
        runs = self._ten_runs(2)
        plan = plan_merges(runs, fan_in=2)
        self.assertEqual(len(plan.steps), 9)  # binary tree over 10 leaves
        self.assertEqual(plan.steps[-1].kind, "final")
        report = recompute_plan(plan)
        self.assertTrue(report.ok, msg=report.errors)
        self.assertEqual(report.checks["steps_checked"], 9)

    def test_ten_runs_constrained_returns_feasible_or_clear_infeasible(self):
        runs = self._ten_runs(3)
        t0 = sum(run_size(r) for r in runs)
        # A peak above T0 but below typical multi-level peaks still allows
        # some schedules; the library must stay internally consistent either way.
        peak = t0 + 250
        try:
            plan = plan_merges(runs, fan_in=3, temp_peak_bytes=peak)
        except Exception as exc:  # noqa: BLE001
            from external_plan import InfeasiblePlanError
            self.assertIsInstance(exc, InfeasiblePlanError)
            return
        self.assertLessEqual(plan.peak_temp_bytes, peak)
        report = recompute_plan(plan)
        self.assertTrue(report.ok, msg=report.errors)


class TestCli(unittest.TestCase):
    def test_cli_plan_and_audit(self):
        root = Path(__file__).resolve().parent.parent
        spec = {
            "fan_in": 2,
            "temp_peak_bytes": 200,
            "runs": [
                {"id": "a", "counts": {"1": 4, "2": 1}},
                {"id": "b", "counts": {"2": 3, "3": 2}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "spec.json"
            out_path = Path(tmp) / "plan.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "external_plan.cli", "plan",
                 str(spec_path), "--out", str(out_path)],
                cwd=str(root), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("audit=OK", proc.stdout)
            self.assertTrue(out_path.exists())
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["fan_in"], 2)
            self.assertEqual(data["final_counts"], {"1": 4, "2": 4, "3": 2})
            self.assertGreaterEqual(len(data["steps"]), 1)


if __name__ == "__main__":
    unittest.main()
