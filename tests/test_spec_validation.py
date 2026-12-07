"""Tests for defensive spec validation (all malformed inputs must be rejected)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import (
    BaseRegion,
    HeapSpec,
    ObjectSpec,
    RefSpec,
    SpecError,
    TrampolinePolicy,
    emitter_ids,
    scenario,
    validate_spec,
)


def base_spec(**overrides) -> HeapSpec:
    kwargs = dict(
        heap_start=0x1000,
        heap_size=0x1000,
        bases=(BaseRegion("B0", 0x1000, 16),),
        objects=(ObjectSpec("A", 64, 8), ObjectSpec("B", 64, 8)),
        refs=(RefSpec("r1", "A", "B", slot=0),),
        trampoline=TrampolinePolicy(),
        endian="little",
    )
    kwargs.update(overrides)
    return HeapSpec(**kwargs)


class TestSpecValidation(unittest.TestCase):
    def test_all_named_scenarios_valid(self):
        from heap_planner import SCENARIO_NAMES

        for name in SCENARIO_NAMES:
            validate_spec(scenario(name))  # must not raise

    def test_empty_bases_and_objects_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(base_spec(bases=()))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(objects=()))

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    bases=(BaseRegion("B0", 0), BaseRegion("B0", 1)),
                )
            )
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(ObjectSpec("A", 8), ObjectSpec("A", 8)),
                )
            )
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    refs=(
                        RefSpec("r1", "A", "B", 0),
                        RefSpec("r1", "A", "B", 2),
                    ),
                )
            )

    def test_unknown_reference_endpoints_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(base_spec(refs=(RefSpec("r", "GHOST", "B"),)))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(refs=(RefSpec("r", "A", "GHOST"),)))

    def test_bad_narrow_width_rejected(self):
        for bits in (0, 7, 12, 24, 128):
            with self.assertRaises(SpecError):
                validate_spec(base_spec(bases=(BaseRegion("B0", 0, bits),)))

    def test_bad_alignment_and_size_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(base_spec(objects=(ObjectSpec("A", 64, alignment=6),)))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(objects=(ObjectSpec("A", 0, 8),)))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(objects=(ObjectSpec("A", -4, 8),)))

    def test_fixed_address_must_be_inside_and_aligned(self):
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(ObjectSpec("A", 64, 8, fixed_address=0x0FFF),)
                )
            )
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(ObjectSpec("A", 64, 8, fixed_address=0x1001),)
                )
            )
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(
                        ObjectSpec("A", 64, 8, fixed_address=0x1F00),
                        ObjectSpec("B", 64, 8, fixed_address=0x1F20),
                    )
                )
            )

    def test_fixed_objects_overlap_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(
                        ObjectSpec("A", 32, 16, fixed_address=0x1000),
                        ObjectSpec("B", 32, 16, fixed_address=0x1010),
                    )
                )
            )

    def test_duplicate_slot_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    refs=(
                        RefSpec("r1", "A", "B", slot=4),
                        RefSpec("r2", "A", "B", slot=4),
                    )
                )
            )

    def test_identity_cookie_must_fit(self):
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    objects=(
                        ObjectSpec(
                            "A", 8, 8, identity=b"TOO-LONG-COOKIE",
                            identity_offset=0,
                        ),
                    )
                )
            )

    def test_bad_trampoline_policy_rejected(self):
        with self.assertRaises(SpecError):
            validate_spec(base_spec(trampoline=TrampolinePolicy(size=0)))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(trampoline=TrampolinePolicy(alignment=3)))
        with self.assertRaises(SpecError):
            validate_spec(
                base_spec(
                    trampoline=TrampolinePolicy(
                        size=4, wide_bits=64, pointer_offset=0
                    )
                )
            )

    def test_bad_endian_and_heap(self):
        with self.assertRaises(SpecError):
            validate_spec(base_spec(endian="middle"))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(heap_size=0))
        with self.assertRaises(SpecError):
            validate_spec(base_spec(heap_start=-1))

    def test_emitter_ids_preserve_first_appearance(self):
        spec = scenario("interleaved_gaps")
        self.assertEqual(emitter_ids(spec), ["S1", "S2", "S3"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
