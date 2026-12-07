import json
import unittest

from external_plan import (
    ExecutionPlan,
    InitialRun,
    InfeasiblePlanError,
    plan_merges,
    recompute_plan,
)
from external_plan.codec import DEFAULT_CODEC, rle_encoded_size

from _support import CountingCodec, make_runs


class TestTwoRunHandAccounting(unittest.TestCase):
    def test_disjoint_single_final_merge_exact_bytes(self):
        # Each run is one (key, count=1) record: key 1/2/3 each encode to
        # 3 bytes, so each initial run is 3 B and the union segment is 9 B.
        runs = make_runs([{1: 1}, {2: 1}])
        plan = plan_merges(runs, fan_in=2, temp_peak_bytes=64)

        self.assertIsInstance(plan, ExecutionPlan)
        self.assertEqual(len(plan.steps), 1)
        step = plan.steps[0]
        self.assertEqual(step.kind, "final")
        self.assertEqual(step.input_ids, ("run:r0", "run:r1"))
        self.assertEqual(step.output_id, "merge:1")
        self.assertEqual(step.fan_in_used, 2)
        self.assertEqual(step.read_bytes, 3 + 3)
        self.assertEqual(step.write_bytes, rle_encoded_size({1: 1, 2: 1}))
        self.assertEqual(step.write_bytes, 6)
        self.assertEqual(step.live_before_bytes, 6)
        # Final output is streamed off the temp disk: no output added.
        self.assertEqual(step.temp_peak_bytes, 6)
        self.assertEqual(step.space_after_bytes, 6)  # output replaces inputs
        self.assertEqual(plan.total_read_bytes, 6)
        self.assertEqual(plan.total_write_bytes, 6)
        self.assertEqual(plan.total_bytes, 12)
        self.assertEqual(plan.initial_temp_bytes, 6)
        self.assertEqual(plan.peak_temp_bytes, 6)
        self.assertEqual(plan.final_counts, {1: 1, 2: 1})

        report = recompute_plan(plan)
        self.assertTrue(report.ok, msg=report.errors)

    def test_overlapping_keys_shrink_output(self):
        # r0={1:10,2:1} -> records: key1 count10 (count varint 10 = 1B),
        # key2 count1; r1={2:10,3:1}.  Shared key 2 combines into one record.
        runs = make_runs([{1: 10, 2: 1}, {2: 10, 3: 1}])
        s0 = rle_encoded_size(runs[0].counts)
        s1 = rle_encoded_size(runs[1].counts)
        sunion = rle_encoded_size({1: 10, 2: 11, 3: 1})
        self.assertLess(sunion, s0 + s1)  # intersection really changes bytes

        plan = plan_merges(runs, fan_in=2)
        step = plan.steps[0]
        self.assertEqual(step.read_bytes, s0 + s1)
        self.assertEqual(step.write_bytes, sunion)
        self.assertEqual(plan.total_bytes, s0 + s1 + sunion)
        self.assertEqual(plan.final_counts, {1: 10, 2: 11, 3: 1})
        self.assertTrue(recompute_plan(plan).ok)

    def test_dict_inputs_and_json_roundtrip(self):
        spec_runs = [
            {"id": "alpha", "counts": {"1": 2}},
            {"id": "beta", "counts": {"1": 3, "2": 4}},
        ]
        plan = plan_merges(spec_runs, fan_in=2)
        self.assertEqual(plan.steps[0].input_ids, ("run:alpha", "run:beta"))
        payload = json.loads(json.dumps(plan.to_dict()))
        self.assertEqual(payload["total_bytes"], plan.total_bytes)
        self.assertEqual(payload["final_counts"], {"1": 5, "2": 4})
        self.assertEqual(len(payload["steps"]), 1)


class TestSingleRunBoundary(unittest.TestCase):
    def test_one_run_needs_no_merge(self):
        run = InitialRun(counts={5: 2, 1: 9}, run_id="solo")
        plan = plan_merges([run], fan_in=2, temp_peak_bytes=100)
        self.assertTrue(plan.trivial_single_run)
        self.assertEqual(plan.steps, ())
        self.assertEqual(plan.tree.node_id, "run:solo")
        self.assertEqual(plan.final_counts, {1: 9, 5: 2})
        self.assertEqual(plan.total_read_bytes, 0)
        self.assertEqual(plan.total_write_bytes, rle_encoded_size(run.counts))
        self.assertEqual(plan.total_bytes, plan.total_write_bytes)
        self.assertEqual(plan.peak_temp_bytes, plan.initial_temp_bytes)
        report = recompute_plan(plan)
        self.assertTrue(report.ok, msg=report.errors)

    def test_one_run_over_peak_raises(self):
        run = InitialRun(counts={i: 1 for i in range(20)})
        with self.assertRaises(InfeasiblePlanError):
            plan_merges([run], fan_in=2, temp_peak_bytes=10)
        result = plan_merges([run], fan_in=2, temp_peak_bytes=10,
                             on_infeasible="none")
        self.assertIsNone(result)


class TestValidation(unittest.TestCase):
    def test_too_many_runs(self):
        runs = [InitialRun(counts={i: 1}) for i in range(11)]
        with self.assertRaises(ValueError):
            plan_merges(runs, fan_in=2)

    def test_empty_runs(self):
        with self.assertRaises(ValueError):
            plan_merges([], fan_in=2)

    def test_bad_fan_in(self):
        runs = make_runs([{1: 1}, {2: 1}])
        for bad in (1, 0, -2, 3.0, True):
            with self.assertRaises(ValueError):
                plan_merges(runs, fan_in=bad)

    def test_bad_peak(self):
        runs = make_runs([{1: 1}, {2: 1}])
        with self.assertRaises(ValueError):
            plan_merges(runs, fan_in=2, temp_peak_bytes=-1)

    def test_mixed_key_types_rejected(self):
        runs = [InitialRun(counts={1: 1}), InitialRun(counts={"a": 1})]
        with self.assertRaises(TypeError):
            plan_merges(runs, fan_in=2)

    def test_explicit_initial_size_override(self):
        # Override changes read accounting but merged output still codec-sized.
        runs = [
            InitialRun(counts={1: 1}, run_id="a", size_bytes=100),
            InitialRun(counts={2: 1}, run_id="b", size_bytes=200),
        ]
        plan = plan_merges(runs, fan_in=2)
        self.assertEqual(plan.steps[0].read_bytes, 300)
        self.assertEqual(plan.initial_temp_bytes, 300)
        self.assertTrue(recompute_plan(plan).ok)


class TestFanInLevels(unittest.TestCase):
    def test_three_runs_fan_in_3_one_level_vs_fan_in_2(self):
        runs = make_runs([{1: 1}, {2: 1}, {3: 1}])  # each 3 B, union 9 B

        wide = plan_merges(runs, fan_in=3, temp_peak_bytes=None)
        self.assertEqual(len(wide.steps), 1)
        self.assertEqual(wide.steps[0].kind, "final")
        self.assertEqual(wide.steps[0].fan_in_used, 3)
        # read T0=9 + final write 9
        self.assertEqual(wide.total_bytes, 18)

        narrow = plan_merges(runs, fan_in=2, temp_peak_bytes=None)
        self.assertEqual(len(narrow.steps), 2)
        self.assertEqual(narrow.steps[0].kind, "intermediate")
        self.assertEqual(narrow.steps[1].kind, "final")
        # pair output 6; identity T0(9)+Sall(9)+2*6 = 30
        self.assertEqual(narrow.total_bytes, 30)
        self.assertGreater(narrow.total_bytes, wide.total_bytes)
        self.assertTrue(recompute_plan(narrow).ok)
        self.assertTrue(recompute_plan(wide).ok)

    def test_fan_in_cannot_exceed_runs_arity(self):
        runs = make_runs([{1: 1}, {2: 1}])
        plan = plan_merges(runs, fan_in=99)
        self.assertEqual(plan.steps[0].fan_in_used, 2)


class TestCustomCodecSeam(unittest.TestCase):
    def test_counting_codec_drives_pricing_and_audit(self):
        codec = CountingCodec(key_w=7)
        runs = make_runs([{f"a{i}": 1 for i in range(2)},
                          {f"b{i}": 1 for i in range(3)}])
        plan = plan_merges(runs, fan_in=2, codec=codec)
        # Disjoint key sets: singleton sizes 14 and 21; union has 5 keys -> 35.
        self.assertEqual(plan.steps[0].read_bytes, 14 + 21)
        self.assertEqual(plan.steps[0].write_bytes, 35)
        report = recompute_plan(plan, codec=codec)
        self.assertTrue(report.ok, msg=report.errors)


if __name__ == "__main__":
    unittest.main()
