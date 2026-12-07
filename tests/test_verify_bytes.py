"""Byte-level rebuild and identity verification tests.

These tests do not trust the planner's self-report: they materialize the
relocated heap image, decode reference words the way the VM would, and
mutate bytes to prove the verifier actually catches broken identities.
"""

import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import (
    PlanError,
    assert_plan_valid,
    build_relocated_image,
    check_plan,
    plan_heap,
    scenario,
    verify_relocation,
)
from heap_planner.codec import encode_signed, encode_unsigned


class TestRebuiltImage(unittest.TestCase):
    def test_image_size_and_fill(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        image = build_relocated_image(spec, plan, fill=0x00)
        self.assertEqual(len(image), spec.heap_size)
        self.assertEqual(image.count(0xCC), 0)  # explicit fill used

    def test_every_narrow_word_matches_encoded_route(self):
        spec = scenario("interleaved_gaps")
        plan = plan_heap(spec)
        image = build_relocated_image(spec, plan)
        for route in plan.routes:
            base = spec.base(route.base_id)
            width = base.bits // 8
            src = plan.object_addresses[route.source]
            off = src - spec.heap_start + route.slot
            raw = bytes(image[off : off + width])
            expected = encode_signed(route.encoded_offset, base.bits, spec.endian)
            self.assertEqual(
                raw,
                expected,
                f"byte mismatch for {route.ref_id} at 0x{src + route.slot:x}",
            )

    def test_trampoline_cells_contain_relocated_wide_pointers(self):
        spec = scenario("boundary_conflict")
        plan = plan_heap(spec)
        image = build_relocated_image(spec, plan)
        for t in plan.trampolines:
            off = t.address - spec.heap_start + t.pointer_offset
            raw = bytes(image[off : off + t.wide_bits // 8])
            expected = encode_unsigned(
                plan.object_addresses[t.target], t.wide_bits, spec.endian
            )
            self.assertEqual(raw, expected)

    def test_identity_cookies_present_at_relocated_objects(self):
        spec = scenario("interleaved_gaps")
        plan = plan_heap(spec)
        report = verify_relocation(spec, plan)
        self.assertTrue(report.ok, report.summary())
        cookies = {c["object"]: c for c in report.identity_checks}
        self.assertEqual(set(cookies), {"S1", "S2", "S3", "F1", "F2", "F3"})
        self.assertTrue(all(c["ok"] for c in cookies.values()))
        # The cookie bytes physically sit at the relocated address.
        image = build_relocated_image(spec, plan)
        for o in spec.objects:
            if o.identity is None:
                continue
            addr = plan.object_addresses[o.id] + o.identity_offset
            off = addr - spec.heap_start
            self.assertEqual(bytes(image[off : off + len(o.identity)]), o.identity)

    def test_verify_without_explicit_image_rebuilds(self):
        spec = scenario("cycle_and_self")
        plan = plan_heap(spec)
        report = verify_relocation(spec, plan)  # image=None -> rebuild
        self.assertTrue(report.ok)
        self.assertEqual(len(report.references), len(spec.refs))
        self.assertTrue(all(r.ok for r in report.references))

    def test_report_records_decoded_values(self):
        spec = scenario("boundary8")
        plan = plan_heap(spec)
        report = verify_relocation(spec, plan)
        by_id = {r.ref_id: r for r in report.references}
        self.assertEqual(by_id["e_lo"].decoded_offset, -128)
        self.assertEqual(by_id["e_lo"].encoded_bytes_hex, "80")
        self.assertEqual(by_id["e_hi"].decoded_offset, 127)
        self.assertEqual(by_id["e_hi"].encoded_bytes_hex, "7f")
        self.assertEqual(by_id["e_lo"].resolved_object_id, "EDGE_LO")
        self.assertEqual(by_id["e_hi"].resolved_object_id, "EDGE_HI")


class TestTamperDetection(unittest.TestCase):
    def test_corrupt_narrow_word_breaks_identity(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        image = bytearray(build_relocated_image(spec, plan))
        route = plan.route("r1")
        base = spec.base(route.base_id)
        src = plan.object_addresses[route.source]
        off = src - spec.heap_start + route.slot
        # Flip the narrow word to point somewhere else.
        image[off] ^= 0xFF
        report = verify_relocation(spec, plan, image)
        self.assertFalse(report.ok)
        bad = report.failed
        self.assertTrue(any(r.ref_id == "r1" for r in bad))

    def test_corrupt_trampoline_wide_pointer_breaks_target_identity(self):
        spec = scenario("interleaved_gaps")
        plan = plan_heap(spec)
        image = bytearray(build_relocated_image(spec, plan))
        t = plan.trampolines[0]  # serves e2 -> F2
        off = t.address - spec.heap_start + t.pointer_offset
        image[off] ^= 0xFF  # corrupt low byte of the wide target pointer
        report = verify_relocation(spec, plan, image)
        self.assertFalse(report.ok)
        failed_ids = {r.ref_id for r in report.failed}
        self.assertIn("e2", failed_ids)
        # The narrow hop still lands on the trampoline, but the wide final
        # address no longer identifies F2.
        e2 = next(r for r in report.references if r.ref_id == "e2")
        self.assertEqual(e2.mode, "trampoline")
        self.assertNotEqual(e2.resolved_object_id, "F2")

    def test_corrupt_identity_cookie_detected(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        image = bytearray(build_relocated_image(spec, plan))
        a_addr = plan.object_addresses["A"]
        off = a_addr - spec.heap_start  # identity at offset 0
        image[off] = ord("Z")
        report = verify_relocation(spec, plan, image)
        self.assertFalse(report.ok)
        self.assertTrue(any(
            c["object"] == "A" and not c["ok"] for c in report.identity_checks
        ))

    def test_wrong_image_length_reported(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        report = verify_relocation(spec, plan, bytearray(b"\x00" * 4))
        self.assertFalse(report.ok)
        self.assertTrue(any("image length" in e for e in report.layout_errors))


class TestPlanAudit(unittest.TestCase):
    def test_valid_plan_passes_assert(self):
        spec = scenario("interleaved_gaps")
        plan = plan_heap(spec)
        assert_plan_valid(spec, plan)  # should not raise
        self.assertEqual(check_plan(spec, plan), [])

    def test_overlapping_object_address_flagged(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        bad_addresses = dict(plan.object_addresses)
        # Move C on top of A.
        bad_addresses["C"] = bad_addresses["A"]
        bad_plan = replace(plan, object_addresses=bad_addresses)
        errors = check_plan(spec, bad_plan)
        self.assertTrue(any("overlap" in e for e in errors))
        with self.assertRaises(PlanError):
            assert_plan_valid(spec, bad_plan)

    def test_fixed_address_violation_flagged(self):
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        bad_addresses = dict(plan.object_addresses)
        bad_addresses["PIN"] = 0x1000  # pinned at 0x1F00
        bad_plan = replace(plan, object_addresses=bad_addresses)
        errors = check_plan(spec, bad_plan)
        self.assertTrue(any("fixed" in e for e in errors))

    def test_cost_inconsistency_flagged(self):
        spec = scenario("boundary_conflict")
        plan = plan_heap(spec)
        bad_plan = replace(plan, trampoline_bytes=999)
        errors = check_plan(spec, bad_plan)
        self.assertTrue(any("trampoline_bytes" in e for e in errors))

    def test_identity_slot_overlap_flagged(self):
        # Identity cookie at offset 0 collides with a 2-byte ref at slot 0.
        spec = scenario("direct_only")
        plan = plan_heap(spec)
        # direct_only's A identity is at offset 0 and its refs start at 16;
        # craft a mutated spec whose A cookie overlaps r1's slot 16.
        from heap_planner import ObjectSpec, HeapSpec

        objects = tuple(
            replace(o, identity_offset=16) if o.id == "A" else o
            for o in spec.objects
        )
        mutated_spec = replace(spec, objects=objects)
        errors = check_plan(mutated_spec, plan)
        self.assertTrue(any("overlaps ref" in e for e in errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
