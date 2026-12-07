"""Planner behavior on the hand-built normal / boundary / interleaving scenarios."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import (
    NoFeasibleLayout,
    SearchLimit,
    TrampolinePolicy,
    HeapSpec,
    BaseRegion,
    ObjectSpec,
    RefSpec,
    check_plan,
    plan_heap,
    plan_heap_greedy,
    scenario,
    verify_relocation,
    build_relocated_image,
    relocate_and_verify,
)


class TestNamedScenarios(unittest.TestCase):
    def _run(self, name):
        spec = scenario(name)
        result = relocate_and_verify(spec)
        plan = result.plan
        self.assertEqual(check_plan(spec, plan), [], f"plan audit errors for {name}")
        self.assertTrue(plan.optimal, f"{name}: plan should be provably optimal")
        self.assertTrue(result.report.ok, result.report.summary())
        return spec, result

    def test_direct_only_is_zero_trampolines(self):
        spec, result = self._run("direct_only")
        p = result.plan
        self.assertEqual(p.trampoline_count, 0)
        self.assertEqual(p.trampoline_bytes, 0)
        self.assertEqual(p.trampolines, [])
        self.assertTrue(all(r.mode == "direct" for r in p.routes))
        # Every object chose one and the same reachable base in the tie-break.
        self.assertEqual(set(p.base_choices.values()), {"cage0"})
        # Fixed object stays at its pinned address.
        self.assertEqual(p.object_addresses["PIN"], 0x1F00)
        # Self reference resolves to the object's own relocated address.
        self.assertEqual(p.route("r5").reach_address, p.object_addresses["A"])

    def test_boundary8_includes_exact_window_endpoints(self):
        spec, result = self._run("boundary8")
        p = result.plan
        self.assertEqual(p.trampoline_bytes, 0)
        lo_route = p.route("e_lo")
        hi_route = p.route("e_hi")
        self.assertEqual(lo_route.encoded_offset, -128)  # signed 8-bit min
        self.assertEqual(hi_route.encoded_offset, 127)   # signed 8-bit max
        self.assertEqual(lo_route.reach_address, 0x1000)
        self.assertEqual(hi_route.reach_address, 0x10FF)
        # The planner must pick the base whose window actually contains both.
        self.assertEqual(p.base_choices["SRC"], "b8")

    def test_boundary_conflict_forces_exactly_one_trampoline(self):
        spec, result = self._run("boundary_conflict")
        p = result.plan
        # Geometric lower bound: EDGE_LO is reachable only from b8 while FAR
        # at 0x1100 is offset +128 from b8 (one past the 8-bit maximum), and
        # only b_hi reaches FAR while b_hi cannot reach EDGE_LO.  SRC may
        # choose exactly one base, so at least one cell is unavoidable.
        self.assertEqual(p.trampoline_count, 1)
        self.assertEqual(p.trampoline_bytes, 8)
        tramp_route = p.route("c_far")
        self.assertEqual(tramp_route.mode, "trampoline")
        self.assertIsNotNone(tramp_route.trampoline_id)
        tramp = p.trampolines[0]
        self.assertEqual(tramp.target, "FAR")
        self.assertEqual(tramp.served_refs, ("c_far",))
        # The narrow word points at the trampoline, not directly at FAR.
        self.assertEqual(tramp_route.reach_address, tramp.address)
        self.assertTrue(
            0x1000 <= tramp.address < 0x1100
        )  # inside b8's 8-bit window
        # Byte image carries the wide relocated target pointer in the cell.
        image = result.image
        wide = int.from_bytes(
            image[tramp.address - spec.heap_start + tramp.pointer_offset :
               tramp.address - spec.heap_start + tramp.pointer_offset + 8],
            "little",
        )
        self.assertEqual(wide, p.object_addresses["FAR"])

    def test_interleaved_gaps_optimum_and_exact_layout(self):
        spec, result = self._run("interleaved_gaps")
        p = result.plan
        # Two independent per-emitter conflicts => lower bound of 2 cells.
        self.assertEqual(p.trampoline_count, 2)
        self.assertEqual(p.trampoline_bytes, 16)
        self.assertEqual(p.base_choices["S1"], "BA")
        self.assertEqual(p.base_choices["S2"], "BB")
        self.assertEqual(p.base_choices["S3"], "BA")
        # Deterministic packing predicted from the geometry: S1/S2/S3 fill the
        # first gap contiguously; trampoline for e2 lands at 0x20A0 right
        # after S3, and the e4 trampoline lands at 0x2140 right after F2.
        addrs = p.object_addresses
        self.assertEqual(addrs["F1"], 0x2000)
        self.assertEqual(addrs["F2"], 0x2100)
        self.assertEqual(addrs["F3"], 0x2300)
        self.assertEqual(addrs["S1"], 0x2020)
        self.assertEqual(addrs["S2"], 0x2050)
        self.assertEqual(addrs["S3"], 0x2080)
        t0, t1 = p.trampolines
        self.assertEqual((t0.id, t0.address, t0.target, t0.served_refs),
                         ("tramp-0", 0x20A0, "F2", ("e2",)))
        self.assertEqual((t1.id, t1.address, t1.target, t1.served_refs),
                         ("tramp-1", 0x2140, "F3", ("e4",)))
        # Interleaving: tramp-0 sits between object S3 (ends 0x20A0) and the
        # next free bytes, and tramp-1 is immediately after fixed F2.
        self.assertEqual(addrs["S3"] + 32, t0.address)
        self.assertEqual(addrs["F2"] + 64, t1.address)
        # Every route's arithmetic is independently re-audited.
        self.assertEqual(check_plan(spec, p), [])

    def test_alignment_mix_respects_all_alignments(self):
        spec, result = self._run("alignment_mix")
        p = result.plan
        self.assertEqual(p.trampoline_bytes, 0)
        align = {"O1": 1, "O2": 2, "O3": 4, "O4": 16, "O5": 64}
        for oid, a in align.items():
            self.assertEqual(p.object_addresses[oid] % a, 0, oid)
        self.assertEqual(p.object_addresses["O4"], 0x100)  # pinned

    def test_mixed_widths_source_uses_fitting_narrow_base(self):
        spec, result = self._run("mixed_widths")
        p = result.plan
        self.assertEqual(p.trampoline_bytes, 0)
        # Slots are one byte each; the 32-bit base would need 4-byte words and
        # collide, so NARROW must choose the 8-bit "tiny" region.
        self.assertEqual(p.base_choices["NARROW"], "tiny")
        for route in p.routes:
            self.assertEqual(route.narrow_bits, 8)
            self.assertIn(route.encoded_offset, range(-128, 128))

    def test_cycle_and_self_all_direct(self):
        spec, result = self._run("cycle_and_self")
        p = result.plan
        self.assertEqual(p.trampoline_bytes, 0)
        self.assertEqual(p.route("self").mode, "direct")
        # The cycle closes back to P's relocated identity.
        self.assertEqual(p.route("cyc3").reach_address, p.object_addresses["P"])


class TestDeterminismAndSerialization(unittest.TestCase):
    def test_repeated_runs_identical(self):
        spec = scenario("interleaved_gaps")
        p1 = plan_heap(spec)
        p2 = plan_heap(spec)
        self.assertEqual(p1.to_dict(), p2.to_dict())

    def test_plan_dict_is_json_serializable(self):
        for name in ("direct_only", "boundary_conflict", "interleaved_gaps"):
            d = plan_heap(scenario(name)).to_dict()
            text = json.dumps(d)
            again = json.loads(text)
            self.assertEqual(again["trampoline_bytes"], d["trampoline_bytes"])
            self.assertEqual(again["object_addresses"], d["object_addresses"])

    def test_plan_covers_every_object_and_ref(self):
        spec = scenario("interleaved_gaps")
        p = plan_heap(spec)
        self.assertEqual(set(p.object_addresses), {o.id for o in spec.objects})
        self.assertEqual(set(p.base_choices), {o.id for o in spec.objects})
        self.assertEqual({r.ref_id for r in p.routes}, {r.id for r in spec.refs})


class TestGreedyBaseline(unittest.TestCase):
    def test_greedy_plans_verify_and_never_beat_optimum(self):
        for name in [
            "direct_only",
            "boundary8",
            "boundary_conflict",
            "interleaved_gaps",
            "alignment_mix",
            "mixed_widths",
            "cycle_and_self",
        ]:
            spec = scenario(name)
            exact = plan_heap(spec)
            greedy = plan_heap_greedy(spec)
            self.assertFalse(greedy.optimal)
            errors = check_plan(spec, greedy)
            self.assertEqual(errors, [], f"greedy audit {name}: {errors}")
            report = verify_relocation(spec, greedy, build_relocated_image(spec, greedy))
            self.assertTrue(report.ok, report.summary())
            # The exact planner must be at least as good as the heuristic.
            self.assertLessEqual(exact.trampoline_bytes, greedy.trampoline_bytes)


class TestSearchLimitsAndInfeasibility(unittest.TestCase):
    def test_heap_too_small_raises_no_feasible_layout(self):
        spec = HeapSpec(
            heap_start=0,
            heap_size=4,
            bases=(BaseRegion("B", 0, 16),),
            objects=(ObjectSpec("BIG", 8, 1),),
            refs=(),
        )
        with self.assertRaises(NoFeasibleLayout):
            plan_heap(spec)

    def test_slot_width_that_fits_no_base_is_infeasible(self):
        # Object is one byte but the only base uses 16-bit (2-byte) slots.
        spec = HeapSpec(
            heap_start=0x1000,
            heap_size=0x100,
            bases=(BaseRegion("B", 0x1000, 16),),
            objects=(ObjectSpec("TINY", 1, 1), ObjectSpec("T", 8, 8)),
            refs=(RefSpec("r", "TINY", "T", slot=0),),
        )
        with self.assertRaises(NoFeasibleLayout):
            plan_heap(spec)

    def test_node_budget_guard_raises_search_limit(self):
        spec = HeapSpec(
            heap_start=0,
            heap_size=256,
            bases=(BaseRegion("B", 0, 16),),
            objects=(ObjectSpec("A", 8, 8), ObjectSpec("B", 8, 8)),
            refs=(RefSpec("r", "A", "B", slot=0),),
        )
        with self.assertRaises(SearchLimit):
            plan_heap(spec, max_nodes=1)

    def test_no_refs_still_returns_layout(self):
        spec = HeapSpec(
            heap_start=0,
            heap_size=128,
            bases=(BaseRegion("B0", 0, 16), BaseRegion("B1", 64, 8)),
            objects=(ObjectSpec("A", 16, 8), ObjectSpec("F", 8, 8, fixed_address=64)),
            refs=(),
        )
        plan = plan_heap(spec)
        self.assertTrue(plan.optimal)
        self.assertEqual(plan.routes, [])
        self.assertEqual(plan.trampoline_count, 0)
        self.assertEqual(plan.object_addresses["F"], 64)
        report = verify_relocation(spec, plan)
        self.assertTrue(report.ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
