"""Tests for buffer birth/death accounting, last-use release and copies."""

from __future__ import annotations

import unittest

from matrix_chain_planner import (
    KernelSpec,
    Layout,
    MatrixInput,
    PlanRequest,
    best_for_split_tree,
    find_plan,
    iter_split_trees,
    render_parenthesization,
)
from matrix_chain_planner.scenarios import (
    layout_copy_request,
    simple_chain_request,
)

R = Layout.ROW_MAJOR
F = Layout.COL_MAJOR
RRR = frozenset({(R, R, R)})


class BasicTwoMatrixMemoryTests(unittest.TestCase):
    def test_output_and_workspace_counted_in_peak(self) -> None:
        request = simple_chain_request()
        # A0=(4,6)=24 slots, A1=(6,2)=12 slots -> initial live 36.
        # mul (4,6)x(6,2): macs=48, output (4,2)=8, workspace=2*q=12.
        result = find_plan(request)
        self.assertEqual(result.status, "optimal")
        plan = result.plan
        self.assertIsNotNone(plan)
        self.assertEqual(plan.total_macs, 48)
        self.assertEqual(plan.total_copy_elements, 0)
        self.assertEqual(plan.peak_memory, 56)  # 36 + 8 output + 12 ws

        table = plan.memory_table
        table.verify()
        replay = table.replay()
        self.assertEqual(replay.peak, 56)
        self.assertTrue(replay.matches(table))

        peaks = [seg.peak_in_segment for seg in table.segments]
        live_after = [seg.live_after for seg in table.segments]
        self.assertEqual(peaks, [36, 56, 8])  # init, mul, end
        self.assertEqual(live_after, [36, 8, 0])

        mul = plan.steps[0]
        self.assertEqual(mul.kind, "mul")
        self.assertEqual(mul.workspace, 12)
        self.assertEqual(mul.peak_in_segment, 56)
        self.assertEqual(mul.a_layout, R)
        self.assertEqual(mul.b_layout, R)
        self.assertEqual(mul.out_layout, R)

        by_id = {b.buffer_id: b for b in table.lifecycle}
        self.assertEqual(by_id["B0"].death_segment, 1)
        self.assertEqual(by_id["B1"].death_segment, 1)
        self.assertEqual(by_id["out:0:2"].born_segment, 1)
        self.assertEqual(by_id["out:0:2"].death_segment, 2)  # program end
        self.assertEqual(by_id["out:0:2"].read_segments, ())
        # Workspace is transient: it must not appear as a lifecycle buffer.
        self.assertFalse(any("ws" in b.buffer_id for b in table.lifecycle))

    def test_fixed_workspace_shifts_peak(self) -> None:
        matrices = (
            MatrixInput(0, 2, 2, "B0", frozenset({R}), name="A0"),
            MatrixInput(1, 2, 2, "B1", frozenset({R}), name="A1"),
        )
        kernel = KernelSpec("k-ws", RRR, workspace=100)
        request = PlanRequest(matrices, kernels=(kernel,))
        plan = find_plan(request).plan
        # init = 4 + 4 = 8; output = 4; workspace = 100 -> 112.
        self.assertEqual(plan.peak_memory, 112)
        self.assertEqual(plan.steps[0].workspace, 100)

    def test_memory_cap_is_inclusive_boundary(self) -> None:
        # The workspace chain has an exact peak of 56 (see above).
        ok_request = simple_chain_request(memory_cap=56)
        ok_result = find_plan(ok_request)
        self.assertEqual(ok_result.status, "optimal")
        self.assertEqual(ok_result.plan.peak_memory, 56)

        tight_request = simple_chain_request(memory_cap=55)
        tight_result = find_plan(tight_request)
        self.assertEqual(tight_result.status, "infeasible")
        self.assertIsNone(tight_result.plan)
        self.assertEqual(tight_result.min_peak_all, 56)


class SharedAliasTests(unittest.TestCase):
    """Shared underlying ids are one buffer with last-use release."""

    def _alias_three_request(self, cap=None):
        # dims [2,3,3,2]: A0=(2,3) BX, A1=(3,3) B1, A2=(3,2) BX (transpose).
        matrices = (
            MatrixInput(0, 2, 3, "BX", frozenset({R}), name="A0"),
            MatrixInput(1, 3, 3, "B1", frozenset({R}), name="A1"),
            MatrixInput(2, 3, 2, "BX", frozenset({R}), name="A2"),
        )
        kernel = KernelSpec("k-rrr", RRR, workspace=0)
        return PlanRequest(matrices, kernels=(kernel,), memory_cap=cap)

    def test_shared_buffer_counted_once(self) -> None:
        request = self._alias_three_request()
        initial = request.initial_buffers()
        self.assertEqual(sorted((b.buffer_id, b.size) for b in initial),
                         [("B1", 9), ("BX", 6)])
        self.assertEqual(sum(b.size for b in initial), 15)

    def test_remote_alias_retained_until_last_endpoint_use(self) -> None:
        request = self._alias_three_request()
        trees = [
            t for t in iter_split_trees(3)
            if render_parenthesization(t, ["A0", "A1", "A2"]) == "(A0*(A1*A2))"
        ]
        self.assertEqual(len(trees), 1)
        _, best_overall = best_for_split_tree(request, trees[0])
        self.assertIsNotNone(best_overall)
        plan = best_overall  # type: ignore[assignment]

        # Execution: seg1 A1*A2 (reads B1 and the A2 view of BX);
        #            seg2 A0 * O12 (reads the A0 view of BX).
        self.assertEqual([s.step_id for s in plan.steps],
                         ["mul[1,3)", "mul[0,3)"])
        by_id = {b.buffer_id: b for b in plan.memory_table.lifecycle}
        bx = by_id["BX"]
        self.assertEqual(bx.size, 6)
        self.assertEqual(bx.read_segments, (1, 2))
        self.assertEqual(bx.death_segment, 2)  # released after the final mul
        b1 = by_id["B1"]
        self.assertEqual(b1.read_segments, (1,))
        self.assertEqual(b1.death_segment, 1)

        seg_by_no = {s.segment: s for s in plan.memory_table.segments}
        # seg1 peak: init 15 + output O13 (3*2=6) = 21.
        self.assertEqual(seg_by_no[1].peak_in_segment, 21)
        self.assertEqual([d.buffer_id for d in seg_by_no[1].died], ["B1"])
        # seg2 peak: live before = BX(6) + O13(6) = 12; + root output 4 = 16.
        self.assertEqual(seg_by_no[2].peak_in_segment, 16)
        died_seg2 = sorted(d.buffer_id for d in seg_by_no[2].died)
        self.assertEqual(died_seg2, ["BX", "out:1:3"])
        plan.memory_table.verify()


class CopyAccountingTests(unittest.TestCase):
    def test_layout_copy_is_a_real_allocation_and_cost(self) -> None:
        request = layout_copy_request()
        result = find_plan(request)
        self.assertEqual(result.status, "optimal")
        plan = result.plan
        self.assertEqual(
            [s.kind for s in plan.steps], ["copy", "mul"],
        )
        copy_step, mul_step = plan.steps

        self.assertEqual(copy_step.step_id, "copy[0,2):left")
        self.assertEqual(copy_step.copied_side, "left")
        self.assertEqual(copy_step.source_layout, R)
        self.assertEqual(copy_step.dest_layout, F)
        self.assertEqual(copy_step.copy_elements, 8)  # A0 is 2x4
        self.assertEqual(copy_step.born_buffer_ids, ("copy:0:2:left",))
        # Copy segment peak: initial 20 (B0=8, B1=12) + copied dst 8 = 28.
        self.assertEqual(copy_step.peak_in_segment, 28)
        # The source buffer B0 has no further reader after the copy, so it dies
        # at the copy segment; the copied buffer is consumed by the mul.
        table = plan.memory_table
        seg_copy = next(s for s in table.segments if s.segment == 1)
        self.assertEqual([d.buffer_id for d in seg_copy.died], ["B0"])
        self.assertEqual(seg_copy.live_after, 20)  # B1 12 + copy dst 8

        self.assertEqual(mul_step.kind, "mul")
        self.assertEqual(mul_step.a_layout, F)   # kernel requires F for A
        self.assertEqual(mul_step.b_layout, R)
        self.assertEqual(mul_step.out_layout, R)
        self.assertEqual(mul_step.reads, ("copy:0:2:left", "B1"))
        self.assertEqual(mul_step.macs, 24)      # 2*4*3
        self.assertEqual(mul_step.peak_in_segment, 26)  # 20 live + output 6
        self.assertEqual(plan.total_macs, 24)
        self.assertEqual(plan.total_copy_elements, 8)
        self.assertEqual(plan.cost, 32.0)  # default weights: 24 MAC + 8 copied
        self.assertEqual(plan.peak_memory, 28)
        table.verify()
        self.assertTrue(table.replay().matches(table))

    def test_high_copy_weight_avoids_forced_copy_when_kernel_allows(self) -> None:
        # Same chain, but add a row-only kernel and make copies expensive.
        matrices = (
            MatrixInput(0, 2, 4, "B0", frozenset({R}), name="A0"),
            MatrixInput(1, 4, 3, "B1", frozenset({R, F}), name="A1"),
        )
        fa_kernel = KernelSpec("k-fa", frozenset({(F, R, R)}), workspace=0)
        rr_kernel = KernelSpec("k-rr", RRR, workspace=0)
        from matrix_chain_planner import CostWeights

        request = PlanRequest(
            matrices,
            kernels=(fa_kernel, rr_kernel),
            weights=CostWeights(mac=1.0, copy=10.0),
        )
        plan = find_plan(request).plan
        # The RRR kernel consumes A0 row-major directly: no copy at all.
        self.assertEqual(plan.total_copy_elements, 0)
        self.assertEqual([s.kind for s in plan.steps], ["mul"])
        self.assertEqual(plan.steps[0].kernel_id, "k-rr")
        self.assertEqual(plan.cost, 24.0)


class ReplayAllCandidatesTests(unittest.TestCase):
    def test_every_candidate_table_replays(self) -> None:
        from matrix_chain_planner import enumerate_plans
        from matrix_chain_planner.scenarios import order_contrast_request

        for request in (layout_copy_request(), order_contrast_request()):
            plans = enumerate_plans(request)
            self.assertGreater(len(plans), 0)
            for plan in plans:
                plan.memory_table.verify()
                self.assertTrue(plan.memory_table.replay().matches(plan.memory_table))


if __name__ == "__main__":
    unittest.main()
