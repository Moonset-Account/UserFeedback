"""Shared synthetic-instance builders for the test suite."""

from __future__ import annotations

from planner import (
    FusionSpec,
    Problem,
    StepSpec,
    WeightRef,
    WeightSpec,
)


def counterexample_problem() -> Problem:
    """The required counterexample.

    Two node-0 producers finish together:

    * ``A`` feeds *two* node-1 consumers (``K1``, ``K2``): the reusable
      "public" tensor a greedy policy moves first.
    * ``B`` feeds the long critical activity ``P`` (duration 4) and then
      ``Z``: moving ``t:B`` first is what keeps the critical path short.

    Link transfer time is two slots; the horizon is 20.
    """
    steps = [
        StepSpec("A", 0, 2, "v", "fp16", output_size=1),
        StepSpec("B", 0, 2, "v", "fp16", output_size=1),
        StepSpec("K1", 1, 1, "v", "fp16", deps=("A",)),
        StepSpec("K2", 1, 1, "v", "fp16", deps=("A",)),
        StepSpec("P", 1, 4, "v", "fp16", deps=("B",)),
        StepSpec("Z", 1, 1, "v", "fp16", deps=("P",)),
    ]
    return Problem.build(
        weights=[],
        steps=steps,
        node_memory=(100, 100),
        link_time=2,
        horizon=20,
    )


def weight_fetch_problem() -> Problem:
    """Two precision/version variants of one shard, both homed on node 0."""
    weights = [
        WeightSpec("w1", 10, "v1", "fp16", home_node=0),
        WeightSpec("w1", 8, "v2", "int8", home_node=0),
    ]
    steps = [
        StepSpec(
            "s1", 1, 3, "v1", "fp16",
            requires=(WeightRef("w1", "v1", "fp16"),),
        ),
        StepSpec(
            "s2", 1, 2, "v2", "int8",
            requires=(WeightRef("w1", "v2", "int8"),),
            deps=("s1",),
        ),
    ]
    return Problem.build(
        weights=weights,
        steps=steps,
        node_memory=(20, 20),
        link_time=2,
    )


def fusion_problem() -> Problem:
    steps = [
        StepSpec("f1", 0, 2, "v", "fp16", output_size=5, workspace=1),
        StepSpec("f2", 0, 3, "v", "fp16", deps=("f1",), workspace=2),
        StepSpec("f3", 1, 1, "v", "fp16", deps=("f2",)),
    ]
    return Problem.build(
        weights=[],
        steps=steps,
        node_memory=(50, 50),
        link_time=2,
        fusions=[FusionSpec(("f1", "f2"), workspace=4)],
    )


def alternating_chain(length: int, horizon: int) -> Problem:
    steps = [
        StepSpec(
            f"c{i}",
            i % 2,
            2,
            "v",
            "fp16",
            deps=(f"c{i - 1}",) if i else (),
            output_size=2,
        )
        for i in range(length)
    ]
    return Problem.build(
        weights=[],
        steps=steps,
        node_memory=(50, 50),
        link_time=2,
        horizon=horizon,
    )
