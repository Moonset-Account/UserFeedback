"""A sparse row whose contributions cancel although each one is enormous.

This is the case that distinguishes "sum the replicas, then square" from
"square each local contribution": per-local squaring would overflow or report
a gigantic norm, while the synthesized row is exactly zero.
"""

from __future__ import annotations

import math
import unittest

from support import block, clip_step, close, layout, updates_as_dict

from gradclip import GradientClipper, StepStatus


class CancellingRowTests(unittest.TestCase):
    def test_cancelling_row_does_not_contribute_to_the_norm(self) -> None:
        big = 1e200
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, big), ("w1", 0, 4.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, -big)]),
                block("c0", "s1", "proc-c", [("w2", 0, 3.0)]),
            ],
            clip_norm=2.5,
        )
        self.assertIs(result.status, StepStatus.READY)
        # The huge row cancels exactly; only 4 and 3 remain.
        self.assertEqual(result.gradients[("w0", 0)], 0.0)
        self.assertAlmostEqual(result.global_norm, 5.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 0.5, places=15)

        expected_s0 = {("w0", 0): 0.0, ("w1", 0): 2.0}
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), expected_s0)
        self.assertEqual(updates_as_dict(result, "proc-b", "s0"), expected_s0)
        self.assertEqual(updates_as_dict(result, "proc-c", "s1"), {("w2", 0): 1.5})

    def test_cancelling_row_alone_yields_zero_norm_and_no_clipping(self) -> None:
        big = 1e300
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, big)]),
                block("b0", "s0", "proc-b", [("w0", 0, -big)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.global_norm, 0.0)
        self.assertEqual(result.clip_coefficient, 1.0)
        self.assertEqual(updates_as_dict(result, "proc-a", "s0"), {("w0", 0): 0.0})

    def test_cancellation_is_per_element_not_per_block(self) -> None:
        # Row 0 cancels across replicas, row 1 does not.  A row-wise mistake
        # (e.g. summing whole blocks) would be visible here.
        big = 1e150
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, big), ("w0", 1, 6.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, -big), ("w0", 1, -2.0)]),
            ],
            clip_norm=1.0,
        )
        self.assertEqual(result.gradients[("w0", 0)], 0.0)
        self.assertEqual(result.gradients[("w0", 1)], 4.0)
        self.assertAlmostEqual(result.global_norm, 4.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 0.25, places=15)
        self.assertEqual(
            updates_as_dict(result, "proc-a", "s0"),
            {("w0", 0): 0.0, ("w0", 1): 1.0},
        )

    def test_cancelling_row_survives_incremental_collection(self) -> None:
        big = 1e200
        clipper = GradientClipper(layout(), clip_norm=1.0)
        clipper.declare("a0", "b0", "c0")
        clipper.submit(block("a0", "s0", "proc-a", [("w0", 0, big)]))
        self.assertIs(clipper.finalize().status, StepStatus.PENDING)
        clipper.submit(block("b0", "s0", "proc-b", [("w0", 0, -big)]))
        clipper.submit(block("c0", "s1", "proc-c", [("w2", 0, 2.0)]))
        result = clipper.finalize()
        self.assertEqual(result.gradients[("w0", 0)], 0.0)
        self.assertAlmostEqual(result.global_norm, 2.0, places=12)
        self.assertAlmostEqual(result.clip_coefficient, 0.5, places=15)
        self.assertEqual(updates_as_dict(result, "proc-b", "s0"), {("w0", 0): 0.0})
        self.assertEqual(updates_as_dict(result, "proc-c", "s1"), {("w2", 0): 1.0})

    def test_double_precision_cancellation_of_mixed_magnitudes(self) -> None:
        # 1e16 + 1 - 1e16 is 0 in doubles; the synthesized element is exactly
        # what fsum says, and the norm must use it.
        result = clip_step(
            layout(),
            [
                block("a0", "s0", "proc-a", [("w0", 0, 1e16), ("w0", 0, 1.0)]),
                block("b0", "s0", "proc-b", [("w0", 0, -1e16)]),
            ],
            clip_norm=10.0,
        )
        self.assertEqual(result.gradients[("w0", 0)], 1.0)
        self.assertEqual(result.global_norm, 1.0)
        self.assertEqual(result.clip_coefficient, 1.0)


if __name__ == "__main__":
    unittest.main()
