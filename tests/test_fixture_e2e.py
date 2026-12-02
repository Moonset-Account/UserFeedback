"""End-to-end validation on the synthetic debug-session fixture.

This single scenario exercises every requirement called out in the task:

* half-open interval selection and the exact boundary address;
* same-named variables in outer / one-level / nested inline layers;
* variables spanning registers and stack slots (64/96/128/48 bits);
* LSB-first bit slicing placed at variable offsets;
* little-endian memory interpretation with deliberately gapped memory;
* conflict reporting with both sources;
* agreeing overlap and gap-only unknown masks.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore import Restorer, load_scenario  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "debug_session.json"
INNER = ("inner@0x401080",)
NESTED = ("inner@0x401080", "inner2@0x4010A0")


class TestDebugSessionFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table, cls.snapshot = load_scenario(FIXTURE)
        cls.restorer = Restorer(cls.table, cls.snapshot)

    def restore(self, name, pc, path=None):
        return self.restorer.restore(name, pc, path)

    # -- half-open boundaries --------------------------------------------
    def test_counter_before_boundary_uses_register(self):
        result = self.restore("counter", 0x40105F)
        self.assertEqual(result.value, 0x2A)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)
        self.assertEqual(result.selected_label, "counter-before-boundary: eax")

    def test_counter_exactly_at_next_interval_uses_stack(self):
        # pc == 0x401060 == end of first interval == start of second.
        result = self.restore("counter", 0x401060)
        self.assertEqual(result.value, 0x2B)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)
        self.assertEqual(result.selected_label,
                         "counter-at-and-after-boundary: [rbp+0x20]")

    def test_counter_inside_second_interval(self):
        result = self.restore("counter", 0x4010FF)
        self.assertEqual(result.value, 0x2B)

    def test_address_at_final_end_is_unmatched(self):
        from varrestore.errors import LocationNotFoundError
        with self.assertRaises(LocationNotFoundError):
            self.restore("counter", 0x401100)

    # -- cross register + stack variables ---------------------------------
    def test_big_128_spans_rax_and_stack_slot(self):
        result = self.restore("big", 0x401020)
        expected = (0x2233445566778899 << 64) | 0x1122334455667788
        self.assertEqual(result.value, expected)
        self.assertEqual(result.known_mask, (1 << 128) - 1)
        self.assertEqual(result.unknown_mask, 0)

    def test_wide96_spans_r8_and_stack(self):
        result = self.restore("wide96", 0x401020)
        expected = (0xDDCCBBAA << 64) | 0xABCDEF0123456789
        self.assertEqual(result.value, expected)
        self.assertEqual(result.known_mask, (1 << 96) - 1)

    def test_inner_pair_spans_register_slice_and_stack_slice(self):
        result = self.restore("pair", 0x401090, INNER)
        # reg rdx low 16 = 0x0708 at var[0:16]; mem low 32 of 6 LE bytes
        # (0x04030201) at var[16:48].
        self.assertEqual(result.value, 0x040302010708)
        self.assertEqual(result.known_mask, (1 << 48) - 1)

    # -- inline layer same-name variables ---------------------------------
    def test_outer_x(self):
        result = self.restore("x", 0x401020, ())
        self.assertEqual(result.width, 32)
        self.assertEqual(result.value, 0xDEADBEEF)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)

    def test_inner_x_bit_slice(self):
        result = self.restore("x", 0x401090, INNER)
        self.assertEqual(result.width, 16)
        self.assertEqual(result.value, 0xBABE)
        self.assertEqual(result.known_mask, 0xFFFF)

    def test_nested_z_constant(self):
        result = self.restore("z", 0x4010A5, NESTED)
        self.assertEqual(result.value, 0x7E)
        self.assertEqual(result.known_mask, 0xFF)

    def test_same_address_different_inline_path_selects_different_x(self):
        outer = self.restore("x", 0x401080, ())
        inner = self.restore("x", 0x401080, INNER)
        self.assertEqual(outer.value, 0xDEADBEEF)
        self.assertEqual(inner.value, 0xBABE)
        self.assertNotEqual(outer.width, inner.width)

    def test_nested_region_requires_nested_path(self):
        from varrestore.errors import LocationNotFoundError
        with self.assertRaises(LocationNotFoundError):
            self.restore("z", 0x4010A5, INNER)  # missing innermost instance

    # -- gaps -------------------------------------------------------------
    def test_gapped_memory_masks_only_hit_bits(self):
        result = self.restore("gapped", 0x401020)
        self.assertEqual(result.value, 0x302010)
        self.assertEqual(result.known_mask, 0x00FFFFFF)
        self.assertEqual(result.unknown_mask, 0xFFFFFFFFFF000000)
        self.assertEqual(result.covered_mask, 0x00FFFFFF)

    # -- conflicts --------------------------------------------------------
    def test_conflicting_variable_reports_both_sides(self):
        result = self.restore("conf", 0x401020)
        self.assertEqual(result.conflict_mask, 0x10)
        self.assertEqual(result.conflicting_bits(), [4])
        conflict = result.conflicts[0]
        self.assertEqual([opt.value for opt in conflict.options], [0, 1])
        self.assertEqual(conflict.options[0].source.kind, "register")
        self.assertEqual(conflict.options[1].source.kind, "constant")
        # No silent choice: bit 4 absent from the authoritative mask.
        self.assertEqual((result.known_mask >> 4) & 1, 0)
        self.assertEqual(result.known_mask, 0xEF)

    def test_agreeing_overlap_is_clean(self):
        result = self.restore("agree", 0x401020)
        self.assertEqual(result.value, 0x89)
        self.assertEqual(result.known_mask, 0xFF)
        self.assertEqual(result.conflicts, ())

    # -- serialization ----------------------------------------------------
    def test_results_are_json_serializable(self):
        for name, pc, path in [
            ("counter", 0x401060, None),
            ("big", 0x401020, None),
            ("x", 0x401090, INNER),
            ("z", 0x4010A5, NESTED),
            ("conf", 0x401020, None),
            ("gapped", 0x401020, None),
        ]:
            payload = json.dumps(self.restore(name, pc, path).to_dict())
            self.assertTrue(payload)
            parsed = json.loads(payload)
            self.assertIn("known_mask", parsed)
            self.assertIn("conflicts", parsed)

    def test_fixture_declares_ten_specs_with_duplicate_inline_name(self):
        # Two specs share the name "x" (outer layer + inner inline layer);
        # names() reports the unique set while specs keeps both instances.
        self.assertEqual(len(self.table), 10)
        self.assertEqual(len(self.table.specs_named("x")), 2)
        self.assertEqual(self.table.names(),
                         ("counter", "big", "wide96", "x", "pair", "z",
                          "gapped", "conf", "agree"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
