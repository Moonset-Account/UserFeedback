"""Pending-step behaviour, incremental collection and validation failures."""

from __future__ import annotations

import unittest

from support import block, clip_step, layout, updates_as_dict, updates_match

from gradclip import (
    GradientBlock,
    GradientClipper,
    GradientEntry,
    ParameterLayout,
    ShardRoutingError,
    StepStatus,
    UnknownParameterError,
)


class PendingStepTests(unittest.TestCase):
    def test_missing_declared_block_keeps_step_pending(self) -> None:
        result = clip_step(
            layout(),
            [block("a0", "s0", "proc-a", [("w0", 0, 3.0)])],
            clip_norm=1.0,
            declared_blocks=["a0", "c0"],
        )
        self.assertIs(result.status, StepStatus.PENDING)
        self.assertFalse(result.ready)
        self.assertIsNone(result.global_norm)
        self.assertIsNone(result.clip_coefficient)
        self.assertEqual(dict(result.gradients), {})
        self.assertEqual(dict(result.updates), {})
        self.assertEqual(result.declared_blocks, ("a0", "c0"))
        self.assertEqual(result.received_blocks, ("a0",))
        self.assertEqual(result.missing_blocks, ("c0",))
        # Nothing is applied while pending, even for the block that arrived.
        self.assertEqual(result.update_for("proc-a", "s0"), ())

    def test_step_becomes_ready_when_last_block_arrives(self) -> None:
        a0 = block("a0", "s0", "proc-a", [("w0", 0, 3.0)])
        c0 = block("c0", "s1", "proc-c", [("w2", 0, 4.0)])

        pending = clip_step(layout(), [a0], clip_norm=1.0, declared_blocks=["a0", "c0"])
        self.assertIs(pending.status, StepStatus.PENDING)

        done = clip_step(layout(), [a0, c0], clip_norm=1.0, declared_blocks=["a0", "c0"])
        self.assertIs(done.status, StepStatus.READY)
        self.assertEqual(done.missing_blocks, ())
        self.assertAlmostEqual(done.global_norm, 5.0, places=12)
        # Synthesized values are 3 and 4; global norm 5, so clip 1 -> 0.2.
        self.assertAlmostEqual(done.clip_coefficient, 0.2, places=15)
        self.assertTrue(
            updates_match(
                updates_as_dict(done, "proc-a", "s0"), {("w0", 0): 0.6}
            )
        )
        self.assertTrue(
            updates_match(
                updates_as_dict(done, "proc-c", "s1"), {("w2", 0): 0.8}
            )
        )

    def test_declared_list_is_not_an_allow_list(self) -> None:
        # A block that was not declared still contributes once the declared
        # set is complete; dropping uploads silently would corrupt the norm.
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 3.0)]),
                block("extra", "s0", "proc-b", [("w0", 0, 1.0)]),
            ],
            clip_norm=10.0,
            declared_blocks=["a0"],
        )
        self.assertIs(result.status, StepStatus.READY)
        self.assertEqual(result.gradients, {("w0", 0): 4.0})

    def test_zero_declared_with_no_blocks_is_ready(self) -> None:
        result = clip_step(layout(), [], clip_norm=1.0)
        self.assertIs(result.status, StepStatus.READY)
        self.assertEqual(result.missing_blocks, ())

    def test_pending_result_still_reports_duplicates(self) -> None:
        a0 = block("a0", "s0", "proc-a", [("w0", 0, 3.0)])
        result = clip_step(
            layout(), [a0, a0], clip_norm=1.0, declared_blocks=["a0", "b0"]
        )
        self.assertIs(result.status, StepStatus.PENDING)
        self.assertEqual(result.duplicate_blocks, ("a0",))


class IncrementalClipperTests(unittest.TestCase):
    def test_out_of_order_submission_matches_stateless_call(self) -> None:
        blocks = [
            block("a0", "s0", "proc-a", [("w0", 0, 3.0), ("w1", 0, 4.0)]),
            block("b0", "s0", "proc-b", [("w0", 0, 1.0), ("w1_alias", 0, -1.0)]),
            block("c0", "s1", "proc-c", [("w2", 0, 12.0)]),
        ]
        by_id = {b.block_id: b for b in blocks}
        declared = ["a0", "b0", "c0"]

        clipper = GradientClipper(layout(), clip_norm=2.0)
        clipper.declare(*declared)

        first = clipper.submit(by_id["b0"])
        self.assertEqual(first, ())
        self.assertIs(clipper.finalize().status, StepStatus.PENDING)
        self.assertEqual(clipper.missing_blocks, ("a0", "c0"))

        clipper.submit(by_id["c0"], by_id["a0"])
        self.assertEqual(clipper.missing_blocks, ())
        incremental = clipper.finalize()

        stateless = clip_step(layout(), blocks, clip_norm=2.0, declared_blocks=declared)
        self.assertEqual(incremental.status, stateless.status)
        self.assertAlmostEqual(incremental.global_norm, stateless.global_norm, places=15)
        self.assertAlmostEqual(
            incremental.clip_coefficient, stateless.clip_coefficient, places=15
        )
        self.assertEqual(dict(incremental.gradients), dict(stateless.gradients))
        self.assertEqual(
            updates_as_dict(incremental, "proc-b", "s0"),
            updates_as_dict(stateless, "proc-b", "s0"),
        )

    def test_retries_do_not_double_count_incrementally(self) -> None:
        a0 = block("a0", "s0", "proc-a", [("w0", 0, 5.0)])
        clipper = GradientClipper(layout(), clip_norm=1.0)
        clipper.declare("a0", "b0")
        clipper.submit(a0)
        self.assertEqual(clipper.submit(a0), ("a0",))
        self.assertEqual(clipper.submit(a0), ("a0",))
        clipper.submit(block("b0", "s0", "proc-b", [("w0", 0, 1.0)]))

        result = clipper.finalize()
        self.assertEqual(result.gradients, {("w0", 0): 6.0})
        self.assertEqual(result.duplicate_blocks, ("a0",))
        self.assertAlmostEqual(result.clip_coefficient, 1.0 / 6.0, places=15)

    def test_conflicting_retry_raises_incrementally(self) -> None:
        from gradclip import ConflictingBlockError

        clipper = GradientClipper(layout(), clip_norm=1.0)
        clipper.submit(block("a0", "s0", "proc-a", [("w0", 0, 5.0)]))
        with self.assertRaises(ConflictingBlockError):
            clipper.submit(block("a0", "s0", "proc-a", [("w0", 0, 6.0)]))

    def test_finalize_does_not_mutate_collected_state(self) -> None:
        clipper = GradientClipper(layout(), clip_norm=1.0)
        clipper.declare("a0")
        clipper.submit(block("a0", "s0", "proc-a", [("w0", 0, 5.0)]))
        first = clipper.finalize()
        second = clipper.finalize()
        self.assertEqual(dict(first.gradients), dict(second.gradients))
        self.assertEqual(clipper.received_blocks, ("a0",))


class ValidationTests(unittest.TestCase):
    def test_unknown_logical_parameter_is_rejected(self) -> None:
        with self.assertRaises(UnknownParameterError):
            clip_step(
                layout(),
                [block("a0", "s0", "proc-a", [("ghost", 0, 1.0)])],
                clip_norm=1.0,
            )

    def test_alias_chain_is_rejected_by_layout(self) -> None:
        with self.assertRaises(ValueError):
            ParameterLayout(
                aliases={"a": "b", "b": "c"},
                shard_of={"c": "s0"},
                shard_owners={"s0": ("p",)},
            )

    def test_alias_cycle_is_rejected_by_layout(self) -> None:
        with self.assertRaises(ValueError):
            ParameterLayout(
                aliases={"a": "b", "b": "a"},
                shard_of={"w0": "s0"},
                shard_owners={"s0": ("p",)},
            )

    def test_alias_shadowing_storage_name_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ParameterLayout(
                aliases={"w0": "w1"},
                shard_of={"w0": "s0", "w1": "s0"},
                shard_owners={"s0": ("p",)},
            )

    def test_shard_without_owner_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ParameterLayout(
                aliases={}, shard_of={"w0": "s0"}, shard_owners={}
            )

    def test_block_targeting_wrong_shard_is_rejected(self) -> None:
        with self.assertRaises(ShardRoutingError):
            clip_step(
                layout(),
                [block("a0", "s1", "proc-c", [("w0", 0, 1.0)])],
                clip_norm=1.0,
            )

    def test_non_finite_entry_is_rejected(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    GradientEntry("w0", 0, bad)

    def test_boolean_entry_is_rejected(self) -> None:
        with self.assertRaises(TypeError):
            GradientEntry("w0", 0, True)

    def test_negative_row_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            GradientEntry("w0", -1, 1.0)

    def test_block_with_non_entry_payload_is_rejected(self) -> None:
        with self.assertRaises(TypeError):
            GradientBlock(
                block_id="a0",
                shard_id="s0",
                process_id="proc-a",
                entries=((("w0", 0, 1.0)),),  # type: ignore[arg-type]
            )

    def test_negative_clip_norm_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            clip_step(layout(), [], clip_norm=-1.0)

    def test_infinite_clip_norm_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            clip_step(layout(), [], clip_norm=float("inf"))

    def test_blank_declared_block_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            clip_step(layout(), [], declared_blocks=["  "])


if __name__ == "__main__":
    unittest.main()
