"""Core immutable domain objects: byte artifacts, tables, stages, graph, seeds."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .errors import GraphValidationError, SeedValidationError, TransformLookupError

ByteInput = bytes | bytearray | memoryview | str


def to_bytes(value: ByteInput) -> bytes:
    """Coerce supported byte-like values to immutable ``bytes``.

    Strings are encoded as UTF-8.  JSON loaders use this same conversion for
    ordinary textual artifact values.
    """
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, str):
        return value.encode("utf-8")
    raise TypeError(f"cannot convert {type(value).__name__!r} to bytes")


def byte_fingerprint(data: bytes) -> str:
    """Return a stable SHA-256 fingerprint as a lowercase hex string."""
    return hashlib.sha256(data).hexdigest()


def state_key(snapshot: Mapping[str, bytes]) -> frozenset[tuple[str, bytes]]:
    """Return an exact, hashable key for a complete generation snapshot.

    Bytes are compared by value, so this is collision-free in the Python object
    model (unlike a hash-only cycle key).
    """
    return frozenset((artifact_id, bytes(data)) for artifact_id, data in snapshot.items())


def public_key(public_snapshot: Mapping[str, bytes]) -> tuple[tuple[str, bytes], ...]:
    """Return an order-independent exact key for a public snapshot."""
    return tuple(sorted((artifact_id, bytes(data)) for artifact_id, data in public_snapshot.items()))


class TransformTable:
    """A finite exact lookup table from ordered input byte strings to output.

    The table deliberately has no implicit transformation: an unknown input is
    an error because the problem specifies a *given finite transformation table*.
    """

    def __init__(
        self,
        entries: Mapping[Sequence[ByteInput], ByteInput] | Sequence[tuple[Sequence[ByteInput], ByteInput]],
    ) -> None:
        self._entries: dict[tuple[bytes, ...], bytes] = {}
        if isinstance(entries, Mapping):
            items = entries.items()
        else:
            items = entries
        for raw_key, raw_output in items:
            key = tuple(to_bytes(item) for item in raw_key)
            output = to_bytes(raw_output)
            if key in self._entries and self._entries[key] != output:
                raise GraphValidationError(
                    f"transform table has conflicting outputs for input key {key!r}"
                )
            self._entries[key] = output

    @property
    def entries(self) -> Mapping[tuple[bytes, ...], bytes]:
        return self._entries

    def lookup(self, inputs: Sequence[ByteInput]) -> bytes:
        key = tuple(to_bytes(item) for item in inputs)
        try:
            return self._entries[key]
        except KeyError:
            raise TransformLookupError(
                stage_id="<table>",
                required=tuple(f"input[{i}]" for i in range(len(key))),
                input_hashes=tuple(byte_fingerprint(item) for item in key),
            ) from None

    def output_values(self) -> frozenset[bytes]:
        return frozenset(self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: Sequence[ByteInput]) -> bool:
        return tuple(to_bytes(item) for item in key) in self._entries

    def to_jsonable(self) -> list[dict[str, Any]]:
        """Serialize the table with byte strings represented as hex."""
        return [
            {"when": [key_part.hex() for key_part in key], "output": output.hex()}
            for key, output in sorted(self._entries.items(), key=lambda item: item[0])
        ]


@dataclass(frozen=True)
class Stage:
    """One compile stage.

    ``requires`` names artifact slots read from the *previous generation*.
    ``table`` is indexed by the ordered raw byte values of those requirements.
    """

    id: str
    produces: str
    requires: tuple[str, ...]
    table: TransformTable

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise GraphValidationError("stage id must be a non-empty string")
        if not isinstance(self.produces, str) or not self.produces:
            raise GraphValidationError(f"stage {self.id!r} has an empty produces artifact")
        if not self.requires or any(not isinstance(name, str) or not name for name in self.requires):
            raise GraphValidationError(f"stage {self.id!r} requires at least one named artifact")
        if not isinstance(self.table, TransformTable):
            raise GraphValidationError(f"stage {self.id!r} table must be a TransformTable")
        for key in self.table.entries:
            if len(key) != len(self.requires):
                raise GraphValidationError(
                    f"stage {self.id!r} declares {len(self.requires)} required artifacts but a "
                    f"table row has {len(key)} key bytes"
                )

    def read(self, snapshot: Mapping[str, bytes], generation: int | None = None) -> bytes:
        """Read this stage's raw inputs from one completed prior snapshot."""
        inputs: list[bytes] = []
        for artifact_id in self.requires:
            if artifact_id not in snapshot:
                from .errors import MissingArtifactError

                raise MissingArtifactError(self.id, artifact_id, generation)
            inputs.append(snapshot[artifact_id])
        try:
            return self.table.lookup(inputs)
        except TransformLookupError as exc:
            # Attach the real stage/artifact context while preserving the cause.
            raise TransformLookupError(
                stage_id=self.id,
                required=self.requires,
                input_hashes=exc.input_hashes,
            ) from exc


@dataclass(frozen=True)
class BuildGraph:
    """An ordered collection of stages and their artifact dependency graph."""

    stages: tuple[Stage, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.stages:
            raise GraphValidationError("build graph must contain at least one stage")
        stage_ids: set[str] = set()
        producers: dict[str, str] = {}
        for stage in self.stages:
            if not isinstance(stage, Stage):
                raise GraphValidationError("graph stages must be Stage instances")
            if stage.id in stage_ids:
                raise GraphValidationError(f"duplicate stage id {stage.id!r}")
            stage_ids.add(stage.id)
            if stage.produces in producers:
                raise GraphValidationError(
                    f"artifacts {stage.produces!r} is produced by both "
                    f"{producers[stage.produces]!r} and {stage.id!r}"
                )
            producers[stage.produces] = stage.id

    @property
    def producer_map(self) -> Mapping[str, Stage]:
        return {stage.produces: stage for stage in self.stages}

    @property
    def produced_artifact_ids(self) -> tuple[str, ...]:
        return tuple(stage.produces for stage in self.stages)

    def step(self, snapshot: Mapping[str, bytes], generation: int | None = None) -> dict[str, bytes]:
        """Advance one generation.

        All stages read the input snapshot passed in.  The returned snapshot
        starts as a copy so non-produced root/tool artifacts remain available
        to later generations.  Stage outputs are all computed from the same
        prior-generation snapshot; current-round outputs are never read.
        """
        next_snapshot = {artifact_id: bytes(data) for artifact_id, data in snapshot.items()}
        for stage in self.stages:
            next_snapshot[stage.produces] = stage.read(snapshot, generation)
        return next_snapshot

    def dependency_edges(self) -> tuple[tuple[str, str, str], ...]:
        """Return ``(producer_stage, consumer_stage, artifact_id)`` edges.

        Edges are informational.  Cycles are legal because generation
        semantics always use the previous completed snapshot.
        """
        producers = self.producer_map
        edges: list[tuple[str, str, str]] = []
        for consumer in self.stages:
            for artifact_id in consumer.requires:
                producer = producers.get(artifact_id)
                if producer is not None:
                    edges.append((producer.id, consumer.id, artifact_id))
        return tuple(edges)

    def cyclic_stage_groups(self) -> tuple[tuple[str, ...], ...]:
        """Return strongly connected stage groups containing a graph cycle."""
        adjacency: dict[str, set[str]] = {stage.id: set() for stage in self.stages}
        for producer_id, consumer_id, _artifact in self.dependency_edges():
            adjacency[producer_id].add(consumer_id)

        index = 0
        indices: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        groups: list[tuple[str, ...]] = []

        def strong_connect(node: str) -> None:
            nonlocal index
            indices[node] = index
            lowlink[node] = index
            index += 1
            stack.append(node)
            on_stack.add(node)
            for neighbor in sorted(adjacency[node]):
                if neighbor not in indices:
                    strong_connect(neighbor)
                    lowlink[node] = min(lowlink[node], lowlink[neighbor])
                elif neighbor in on_stack:
                    lowlink[node] = min(lowlink[node], indices[neighbor])
            if lowlink[node] == indices[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.remove(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1 or node in adjacency[node]:
                    groups.append(tuple(sorted(component)))

        for stage in self.stages:
            if stage.id not in indices:
                strong_connect(stage.id)
        return tuple(groups)

    def state_space_bound(self) -> int:
        """Bound reachable produced-state combinations after generation zero."""
        bound = 1
        for stage in self.stages:
            bound *= max(1, len(stage.table.output_values()))
        return bound


@dataclass(frozen=True)
class Seed:
    """A source seed: an id and its complete/partial byte snapshot at gen 0."""

    id: str
    artifacts: Mapping[str, ByteInput]

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise SeedValidationError("seed id must be a non-empty string")
        if not isinstance(self.artifacts, Mapping) or not self.artifacts:
            raise SeedValidationError(f"seed {self.id!r} must contain at least one artifact")
        normalized = {
            artifact_id: to_bytes(value)
            for artifact_id, value in self.artifacts.items()
            if isinstance(artifact_id, str) and artifact_id
        }
        if len(normalized) != len(self.artifacts):
            raise SeedValidationError(f"seed {self.id!r} has empty or non-string artifact ids")
        object.__setattr__(self, "artifacts", normalized)

    def snapshot(self) -> dict[str, bytes]:
        return dict(self.artifacts)


@dataclass(frozen=True)
class CycleInfo:
    """A detected exact raw-state cycle.

    ``interval`` is the half-open generation range ``[start_generation,
    repeat_generation)`` containing the distinct cycle states.
    ``repeat_generation`` is the appended occurrence equal to
    ``start_generation``.
    """

    start_generation: int
    end_generation: int
    repeat_generation: int
    length: int

    @property
    def interval(self) -> tuple[int, int]:
        return (self.start_generation, self.repeat_generation)

    def phase(self, generation: int) -> int:
        if generation < self.start_generation:
            raise ValueError("generation is before the cycle start")
        return (generation - self.start_generation) % self.length

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_generation": self.start_generation,
            "end_generation": self.end_generation,
            "repeat_generation": self.repeat_generation,
            "length": self.length,
            "interval_half_open": list(self.interval),
        }
