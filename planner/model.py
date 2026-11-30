"""Input model for the two-node overlapping-inference trajectory planner.

The planner never loads any real model.  Every object below is a plain,
frozen description of synthetic scheduling data:

* :class:`WeightSpec` -- a versioned/precision-specific weight shard variant
  that initially resides on one inference node.
* :class:`WeightRef`  -- a step's requirement for one such shard variant.
* :class:`StepSpec`   -- one inference step pinned to a fixed node with a
  fixed integer duration, dependencies and produced tensor size.
* :class:`FusionSpec` -- an optional same-node dependency chain executed as
  one fused activity that needs an additional temporary workspace.
* :class:`Problem`    -- the complete validated planning instance.

Time is modelled as integer half-open slots ``[start, finish)`` on a horizon
of at most :data:`MAX_HORIZON` slots.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Tuple

NODES = 2
SLOTS_PER_NODE = 2
MAX_STEPS = 10
MAX_HORIZON = 20


@dataclass(frozen=True)
class WeightSpec:
    """A weight shard variant.

    The same shard ``name`` may exist in several ``(version, precision)``
    variants; they are different tensors and cannot replace each other.
    """

    name: str
    size: int
    version: str
    precision: str
    home_node: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("weight name must be a non-empty string")
        if not isinstance(self.size, int) or self.size < 0:
            raise ValueError(f"weight {self.name!r} size must be a non-negative int")
        if self.home_node not in (0, 1):
            raise ValueError(f"weight {self.name!r} home_node must be 0 or 1")
        if not self.version or not self.precision:
            raise ValueError(f"weight {self.name!r} needs version and precision")


@dataclass(frozen=True)
class WeightRef:
    """A step's requirement for a weight shard variant."""

    name: str
    version: str
    precision: str


@dataclass(frozen=True)
class StepSpec:
    """One inference step pinned to ``node``."""

    step_id: str
    node: int
    duration: int
    version: str
    precision: str
    requires: Tuple[WeightRef, ...] = ()
    deps: Tuple[str, ...] = ()
    output_size: int = 0
    workspace: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.step_id, str) or not self.step_id:
            raise ValueError("step_id must be a non-empty string")
        if self.node not in (0, 1):
            raise ValueError(f"step {self.step_id!r} node must be 0 or 1")
        if not isinstance(self.duration, int) or self.duration < 1:
            raise ValueError(f"step {self.step_id!r} duration must be a positive int")
        if not self.version or not self.precision:
            raise ValueError(f"step {self.step_id!r} needs version and precision")
        if not isinstance(self.output_size, int) or self.output_size < 0:
            raise ValueError(f"step {self.step_id!r} output_size must be non-negative")
        if not isinstance(self.workspace, int) or self.workspace < 0:
            raise ValueError(f"step {self.step_id!r} workspace must be non-negative")


@dataclass(frozen=True)
class FusionSpec:
    """A fused activity over a same-node dependency chain.

    ``members`` must be given in execution order; every member after the
    first must directly depend on the previous member.  Edges internal to a
    fusion group do not materialize an activation tensor.
    """

    members: Tuple[str, ...]
    workspace: int = 0

    def __post_init__(self) -> None:
        if len(self.members) < 2:
            raise ValueError("a fusion group needs at least two members")
        if len(set(self.members)) != len(self.members):
            raise ValueError(f"duplicate fusion members in {self.members}")
        if not isinstance(self.workspace, int) or self.workspace < 0:
            raise ValueError("fusion workspace must be a non-negative int")


@dataclass(frozen=True)
class Problem:
    """A validated planning instance.

    Build one with arbitrary sequences; :meth:`validated` normalizes them to
    tuples and checks every cross-reference and structural rule.
    """

    weights: Sequence[WeightSpec]
    steps: Sequence[StepSpec]
    node_memory: Tuple[int, int]
    link_time: int
    fusions: Sequence[FusionSpec] = ()
    horizon: int = MAX_HORIZON

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #
    def validated(self) -> "Problem":
        if not 1 <= len(self.steps) <= MAX_STEPS:
            raise ValueError(f"number of steps must be in 1..{MAX_STEPS}")
        if not isinstance(self.horizon, int) or not 1 <= self.horizon <= MAX_HORIZON:
            raise ValueError(f"horizon must be an int in 1..{MAX_HORIZON}")
        if not isinstance(self.link_time, int) or self.link_time < 1:
            raise ValueError("link_time must be a positive int")
        if (
            not isinstance(self.node_memory, (tuple, list))
            or len(self.node_memory) != NODES
            or not all(isinstance(v, int) and v > 0 for v in self.node_memory)
        ):
            raise ValueError("node_memory must be two positive ints")

        weights = tuple(self.weights)
        weight_keys = set()
        for w in weights:
            if not isinstance(w, WeightSpec):
                raise ValueError("weights must contain WeightSpec instances")
            key = (w.name, w.version, w.precision)
            if key in weight_keys:
                raise ValueError(f"duplicate weight variant {key}")
            weight_keys.add(key)

        steps = tuple(self.steps)
        step_ids = [s.step_id for s in steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("step ids must be unique")
        step_by_id = {s.step_id: s for s in steps}

        for s in steps:
            if not isinstance(s, StepSpec):
                raise ValueError("steps must contain StepSpec instances")
            for ref in s.requires:
                if not isinstance(ref, WeightRef):
                    raise ValueError(f"step {s.step_id!r} requires WeightRef instances")
                if (ref.name, ref.version, ref.precision) not in weight_keys:
                    raise ValueError(
                        f"step {s.step_id!r} requires unknown weight variant "
                        f"({ref.name}, {ref.version}, {ref.precision})"
                    )
            for d in s.deps:
                if d not in step_by_id:
                    raise ValueError(f"step {s.step_id!r} depends on unknown step {d!r}")
                if d == s.step_id:
                    raise ValueError(f"step {s.step_id!r} cannot depend on itself")

        # DAG check via Kahn's algorithm.
        remaining = set(step_ids)
        while remaining:
            ready = [sid for sid in remaining if all(d not in remaining for d in step_by_id[sid].deps)]
            if not ready:
                raise ValueError("dependency graph must be acyclic")
            remaining.difference_update(ready)

        fusions = tuple(self.fusions)
        fused: set[str] = set()
        for f in fusions:
            if not isinstance(f, FusionSpec):
                raise ValueError("fusions must contain FusionSpec instances")
            for m in f.members:
                if m not in step_by_id:
                    raise ValueError(f"fusion references unknown step {m!r}")
                if m in fused:
                    raise ValueError(f"step {m!r} belongs to more than one fusion group")
                fused.add(m)
            nodes = {step_by_id[m].node for m in f.members}
            if len(nodes) != 1:
                raise ValueError(f"fusion {f.members} spans different nodes")
            for prev, nxt in zip(f.members, f.members[1:]):
                if prev not in step_by_id[nxt].deps:
                    raise ValueError(
                        f"fusion {f.members} is not a dependency chain: "
                        f"{nxt!r} does not directly depend on {prev!r}"
                    )

        # Initial residency must already fit; otherwise no legal trajectory exists.
        initial = [0, 0]
        for w in weights:
            initial[w.home_node] += w.size
        for node in range(NODES):
            if initial[node] > self.node_memory[node]:
                raise ValueError(
                    f"initial weight residency on node {node} "
                    f"({initial[node]}) exceeds memory cap {self.node_memory[node]}"
                )

        return Problem(
            weights=weights,
            steps=steps,
            fusions=fusions,
            node_memory=(int(self.node_memory[0]), int(self.node_memory[1])),
            link_time=int(self.link_time),
            horizon=int(self.horizon),
        )

    # Convenience constructors used heavily by tests and callers.
    @classmethod
    def build(
        cls,
        weights: Sequence[WeightSpec],
        steps: Sequence[StepSpec],
        node_memory: Tuple[int, int],
        link_time: int,
        fusions: Sequence[FusionSpec] = (),
        horizon: int = MAX_HORIZON,
    ) -> "Problem":
        return cls(
            weights=weights,
            steps=steps,
            fusions=fusions,
            node_memory=node_memory,
            link_time=link_time,
            horizon=horizon,
        ).validated()
