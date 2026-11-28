"""Core scenarios: replica summation, aliasing, clipping coefficients, scatter."""

from __future__ import annotations

import math
import unittest

from support import block, clip_step, close, layout, updates_as_dict


class ReplicaSummationTests(unittest.TestCase):
    def test_replicas_are_summed_before_squaring(self) -> None:
        # proc-a sees +6, proc-b sees +8 on the same element.  The synthesized
        # value is 14, so the norm treats one element of 14, not 6^2 + 8^2.
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 6.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, 8.0)]),
            ],
            clip_norm=1.0,
        )
        self.assertTrue(result.ready)
        self.assertAlmostEqual(result.global_norm, 14.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 1.0 / 14.0, places=15)
        self.assertEqual(result.gradients[("w0", 0)], 14.0)

    def test_norm_differs_from_local_norm_sum(self) -> None:
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 3.0), ("w1", 0, 4.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, 1.0), ("w1", 0, 0.0)]),
            ],
            clip_norm=100.0,
        )
        # synthesized: (4, 4) -> norm sqrt(32); local norms would be 5 and 1.
        self.assertAlmostEqual(result.global_norm, math.hypot(4.0, 4.0), places=12)
        self.assertAlmostEqual(result.clip_coefficient, 1.0, places=15)

    def test_aliases_collapse_to_one_storage_element(self) -> None:
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w1", 0, 2.0)]),
                block("b0", "s0", "proc-b", [("w1_alias", 0, 3.0)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.gradients, {("w1", 0): 5.0})
        self.assertAlmostEqual(result.global_norm, 5.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 0.2, places=15)
        # The alias must not produce a second update entry anywhere.
        for shard_updates in result.updates.values():
            for entries in shard_updates.values():
                names = [entry.param for entry in entries]
                self.assertEqual(names.count("w1"), 1)
                self.assertNotIn("w1_alias", names)

    def test_alias_and_storage_on_same_process_are_one_update(self) -> None:
        result = clip_step(
            layout(),
            [block("a0", "s0", "proc-a", [("w1", 0, 1.0), ("w1_alias", 0, 1.0)])],
            clip_norm=1.0,
        )
        self.assertEqual(result.gradients, {("w1", 0): 2.0})
        for process in ("proc-a", "proc-b"):
            self.assertEqual(len(result.update_for(process, "s0")), 1)

    def test_rows_are_independent_elements(self) -> None:
        result = clip_step(
            layout(),
            [
                block(
                    "a0",
                    "s0",
                    "proc-a",
                    [("w0", 0, 3.0), ("w0", 1, 4.0), ("w0", 0, 0.0)],
                )
            ],
            clip_norm=10.0,
        )
        self.assertAlmostEqual(result.global_norm, 5.0, places=12)
        self.assertEqual(result.gradients, {("w0", 0): 3.0, ("w0", 1): 4.0})


class DuplicateBlockTests(unittest.TestCase):
    def test_exact_retry_is_counted_once(self) -> None:
        original = block("a0", "s0", "proc-a", [("w0", 0, 4.0)])
        result = clip_step(layout(), [original, original, original], clip_norm=1.0)
        self.assertEqual(result.gradients, {("w0", 0): 4.0})
        self.assertAlmostEqual(result.global_norm, 4.0, places=12)
        self.assertEqual(result.duplicate_blocks, ("a0",))

    def test_rebuilt_retry_with_same_payload_is_counted_once(self) -> None:
        first = block("a0", "s0", "proc-a", [("w0", 0, 4.0)])
        retry = block("a0", "s0", "proc-a", [("w0", 0, 4.0)])
        result = clip_step(layout(), [first, retry], clip_norm=1.0)
        self.assertEqual(result.gradients, {("w0", 0): 4.0})
        self.assertEqual(result.duplicate_blocks, ("a0",))

    def test_retry_with_entry_order_swapped_is_still_a_duplicate(self) -> None:
        first = block("a0", "s0", "proc-a", [("w0", 0, 1.0), ("w1", 0, 2.0)])
        retry = block("a0", "s0", "proc-a", [("w0", 0, 1.0), ("w1", 0, 2.0)])
        result = clip_step(layout(), [first, retry], clip_norm=5.0)
        self.assertEqual(result.gradients, {("w0", 0): 1.0, ("w1", 0): 2.0})
        self.assertEqual(result.duplicate_blocks, ("a0",))

    def test_conflicting_retry_is_rejected(self) -> None:
        from gradclip import ConflictingBlockError

        good = block("a0", "s0", "proc-a", [("w0", 0, 4.0)])
        bad = block("a0", "s0", "proc-a", [("w0", 0, 5.0)])
        with self.assertRaises(ConflictingBlockError):
            clip_step(layout(), [good, bad])

    def test_same_payload_different_block_ids_both_count(self) -> None:
        # Two genuinely distinct uploads with identical numbers are not a
        # retry: only the block id decides.
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 4.0)]),
                block("a1", "s0", "proc-a", [("w0", 0, 4.0)]),
            ],
            clip_norm=100.0,
        )
        self.assertEqual(result.gradients, {("w0", 0): 8.0})
        self.assertEqual(result.duplicate_blocks, ())


class ScatterTests(unittest.TestCase):
    def test_updates_reach_every_replica_of_the_shard(self) -> None:
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 3.0)]),
                block("c0", "s1", "proc-c", [("w2", 0, 4.0)]),
            ],
            clip_norm=5.0,
        )
        self.assertAlmostEqual(result.clip_coefficient, 1.0, places=15)
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), {("w0", 0): 3.0})
        self.assertEqual(updates_as_dict(result, "proc-b", "s0"), {("w0", 0): 3.0})
        self.assertEqual(updates_as_dict(result, "proc-c", "s1"), {("w2", 0): 4.0})
        # proc-c does not own s0 and must not receive its block.
        self.assertEqual(result.update_for("proc-c", "s0"), ())

    def test_coefficient_applies_to_every_scattered_value(self) -> None:
        result = clip_step(
            layout(),
            [block("a0", "s0", "proc-a", [("w0", 0, 3.0), ("w1", 0, 4.0)])],
            clip_norm=2.5,
        )
        self.assertAlmostEqual(result.global_norm, 5.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 0.5, places=15)
        expected = {("w0", 0): 1.5, ("w1", 0): 2.0}
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), expected)
        self.assertEqual(updates_as_dict(result, "proc-b", "s0"), expected)

    def test_updates_are_immutable_snapshots(self) -> None:
        result = clip_step(
            layout(), [block("a0", "s0", "proc-a", [("w0", 0, 1.0)])], clip_norm=1.0
        )
        with self.assertRaises(TypeError):
            result.updates["proc-a"]["s0"] = ()  # type: ignore[index]

    def test_zero_clip_norm_zeroes_updates(self) -> None:
        result = clip_step(
            layout(), [block("a0", "s0", "proc-a", [("w0", 0, 7.0)])], clip_norm=0.0
        )
        self.assertEqual(result.clip_coefficient, 0.0)
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), {("w0", 0): 0.0})
        # Signed zero is normalised so nominal duplicates compare equal.
        self.assertEqual(
            str(updates_as_dict(result, "proc-b", "s0")[("w0", 0)]), "0.0"
        )

    def test_empty_step_is_ready_with_unit_coefficient(self) -> None:
        result = clip_step(layout(), [], clip_norm=1.0)
        self.assertTrue(result.ready)
        self.assertEqual(result.global_norm, 0.0)
        self.assertEqual(result.clip_coefficient, 1.0)
        self.assertEqual(dict(result.updates), {})


class NormEdgeCaseTests(unittest.TestCase):
    def test_norm_without_clipping_keeps_values(self) -> None:
        result = clip_step(
            layout(), [block("a0", "s0", "proc-a", [("w0", 0, 0.25)])], clip_norm=1.0
        )
        self.assertAlmostEqual(result.global_norm, 0.25, places=15)
        self.assertEqual(result.clip_coefficient, 1.0)

    def test_huge_values_do_not_overflow_the_norm(self) -> None:
        # Squaring 1.5e308 overflows a double (1.5e308 ** 2 -> inf); the scaled
        # accumulation must still produce the right coefficient.
        big = 1.5e308
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, big)]),
                block("c0", "s1", "proc-c", [("w2", 0, big)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.global_norm, math.inf)
        self.assertAlmostEqual(
            result.clip_coefficient, 1.0 / (math.sqrt(2.0) * big), places=0
        )
        self.assertGreater(result.clip_coefficient, 1e-309)
        self.assertLess(result.clip_coefficient, 1e-307)

    def test_norm_at_the_very_top_of_the_double_range_stays_finite(self) -> None:
        # Two elements of 1e308 give 1.414e308, which still fits in a double:
        # the norm must not be reported as infinite.
        big = 1e308
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, big)]),
                block("c0", "s1", "proc-c", [("w2", 0, big)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.global_norm, math.sqrt(2.0) * big)
        self.assertAlmostEqual(
            result.clip_coefficient, 1.0 / (math.sqrt(2.0) * big), places=0
        )

    def test_tiny_values_do_not_underflow_to_a_wrong_coefficient(self) -> None:
        tiny = 1e-300
        result = clip_step(
            layout(), [block("a0", "s0", "proc-a", [("w0", 0, tiny)])], clip_norm=1.0
        )
        self.assertAlmostEqual(result.global_norm, tiny, places=0)
        self.assertEqual(result.clip_coefficient, 1.0)

    def test_summed_element_that_overflows_is_rejected(self) -> None:
        from gradclip import ClipError

        # Local contributions are finite, but their sum is not representable.
        with self.assertRaises(ClipError):
            clip_step(
                layout(),
                [block("a0", "s0", "proc-a", [("w0", 0, 1.7e308), ("w0", 0, 1.7e308)])],
                clip_norm=1.0,
            )

    def test_summed_element_survives_intermediate_overflow(self) -> None:
        # 1.7e308 + 1.7e308 would overflow an fsum; the third tap brings the
        # exact total back into range, so this element is perfectly ordinary.
        result = clip_step(
            layout(),
            [
                block(
                    "a0",
                    "s0",
                    "proc-a",
                    [("w0", 0, 1.7e308), ("w0", 0, 1.7e308), ("w0", 0, -1.7e308)],
                )
            ],
            clip_norm=1.0,
        )
        self.assertAlmostEqual(result.global_norm, 1.7e308, places=0)
        self.assertLess(result.clip_coefficient, 1e-307)

    def test_summed_contributions_that_cancel_are_not_clipped(self) -> None:
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 5.0), ("w0", 1, -5.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, -5.0), ("w0", 1, 5.0)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.global_norm, 0.0)
        self.assertEqual(result.clip_coefficient, 1.0)
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), {("w0", 0): 0.0, ("w0", 1): 0.0})


if __name__ == "__main__":
    unittest.main()
