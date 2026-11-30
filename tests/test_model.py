"""Validation and structural tests for the input model."""

from __future__ import annotations

import unittest

from planner import (
    MAX_HORIZON,
    MAX_STEPS,
    FusionSpec,
    Problem,
    StepSpec,
    WeightRef,
    WeightSpec,
)


class ModelValidationTest(unittest.TestCase):
    def test_rejects_unknown_weight_reference(self) -> None:
        steps = [
            StepSpec(
                "s", 0, 1, "v", "fp16",
                requires=(WeightRef("missing", "v", "fp16"),),
            )
        ]
        with self.assertRaises(ValueError):
            Problem.build(weights=[], steps=steps, node_memory=(8, 8), link_time=1)

    def test_rejects_unknown_dependency_and_self_dep(self) -> None:
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[],
                steps=[StepSpec("s", 0, 1, "v", "fp16", deps=("ghost",))],
                node_memory=(8, 8),
                link_time=1,
            )
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[],
                steps=[StepSpec("s", 0, 1, "v", "fp16", deps=("s",))],
                node_memory=(8, 8),
                link_time=1,
            )

    def test_rejects_cyclic_graph(self) -> None:
        steps = [
            StepSpec("a", 0, 1, "v", "fp16", deps=("b",)),
            StepSpec("b", 0, 1, "v", "fp16", deps=("a",)),
        ]
        with self.assertRaises(ValueError):
            Problem.build(weights=[], steps=steps, node_memory=(8, 8), link_time=1)

    def test_rejects_step_count_and_horizon_bounds(self) -> None:
        ok = [StepSpec(f"s{i}", 0, 1, "v", "fp16") for i in range(MAX_STEPS)]
        Problem.build(weights=[], steps=ok, node_memory=(8, 8), link_time=1)
        too_many = ok + [StepSpec("extra", 0, 1, "v", "fp16")]
        with self.assertRaises(ValueError):
            Problem.build(weights=[], steps=too_many, node_memory=(8, 8), link_time=1)
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[], steps=ok, node_memory=(8, 8), link_time=1,
                horizon=MAX_HORIZON + 1,
            )
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[], steps=ok, node_memory=(8, 8), link_time=1, horizon=0,
            )

    def test_rejects_fusion_across_nodes_and_broken_chain(self) -> None:
        steps = [
            StepSpec("a", 0, 1, "v", "fp16"),
            StepSpec("b", 1, 1, "v", "fp16", deps=("a",)),
        ]
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[], steps=steps, node_memory=(8, 8), link_time=1,
                fusions=[FusionSpec(("a", "b"))],
            )
        steps2 = [
            StepSpec("a", 0, 1, "v", "fp16"),
            StepSpec("b", 0, 1, "v", "fp16"),
        ]
        with self.assertRaises(ValueError):
            Problem.build(
                weights=[], steps=steps2, node_memory=(8, 8), link_time=1,
                fusions=[FusionSpec(("a", "b"))],
            )

    def test_rejects_initial_residency_overflow(self) -> None:
        weights = [WeightSpec("big", 10, "v", "fp16", home_node=0)]
        steps = [StepSpec("s", 1, 1, "v", "fp16")]
        with self.assertRaises(ValueError):
            Problem.build(
                weights=weights, steps=steps, node_memory=(5, 50), link_time=1,
            )

    def test_duplicate_weight_variant_rejected(self) -> None:
        weights = [
            WeightSpec("w", 4, "v", "fp16", 0),
            WeightSpec("w", 4, "v", "fp16", 1),
        ]
        with self.assertRaises(ValueError):
            Problem.build(
                weights=weights,
                steps=[StepSpec("s", 0, 1, "v", "fp16")],
                node_memory=(50, 50),
                link_time=1,
            )


if __name__ == "__main__":
    unittest.main()
